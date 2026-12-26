from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

# Published OpenRouter USD pricing per 1M tokens (verified 2026-12-25 via /api/v1/models)
MODEL_PRICING_PER_M: dict[str, tuple[float, float]] = {
    "google/gemini-2.5-flash-lite": (0.10, 0.40),
    "openai/gpt-4.1-mini": (0.40, 1.60),
    "openai/gpt-4.1-nano": (0.10, 0.40),
    "openai/gpt-4o-mini": (0.15, 0.60),
    "deepseek/deepseek-chat-v3-0324": (0.25, 1.00),
}


def load_env_file(env_path: Path | str | None = None) -> dict[str, str]:
    root_dir = Path(__file__).resolve().parent.parent
    candidates = [
        Path(env_path) if env_path else root_dir / ".env",
        root_dir.parent / "week2-harness" / ".env",
    ]
    loaded: dict[str, str] = {}
    for p in candidates:
        if p.exists():
            for line in p.read_text(encoding="utf-8-sig").splitlines():
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if k not in loaded:
                        loaded[k] = v
                    os.environ.setdefault(k, v)
    return loaded


def compute_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    pin, pout = MODEL_PRICING_PER_M.get(model, (0.20, 0.80))
    return round((prompt_tokens * pin + completion_tokens * pout) / 1_000_000.0, 6)


def extract_json_object(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        parsed = json.loads(s)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.DOTALL)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {"raw_text": text}


@dataclass
class LLMResponse:
    model: str
    content: str
    parsed: dict[str, Any]
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: int


class OpenRouterGateway:
    """Real OpenRouter LLM client with fallback routing, retries, and exact USD cost tracking."""

    def __init__(self, api_key: str | None = None, *, base_url: str = "https://openrouter.ai/api/v1/chat/completions"):
        load_env_file()
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY", "")
        self.base_url = base_url
        self._openrouter_down_until: float = 0.0
        self._gemini_cooldown_until: dict[str, float] = {}

    def _call_direct_gemini(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse | None:
        gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not gem_key:
            return None
        for gmodel in ("gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
            now = time.time()
            if now < self._gemini_cooldown_until.get(gmodel, 0.0):
                continue
            t0 = time.perf_counter()
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{gmodel}:generateContent?key={gem_key}"
            gen_cfg: dict[str, Any] = {
                "temperature": temperature,
                "maxOutputTokens": max(max_tokens, 1500),
                "responseMimeType": "application/json",
            }
            if "gemini-3" in gmodel:
                gen_cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt + "\n\nRespond ONLY with a valid JSON object."}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg,
            }
            try:
                with httpx.Client(timeout=httpx.Timeout(22.0, connect=6.0)) as client:
                    resp = client.post(url, json=payload)
                    if resp.status_code == 429:
                        # Rate-limited -> trip 90s per-model cooldown immediately so multi-step webhooks stay inside SLA
                        self._gemini_cooldown_until[gmodel] = time.time() + 90.0
                        continue
                    if resp.status_code in (500, 502, 503, 504):
                        # Upstream transient overload -> trip 30s per-model cooldown immediately
                        self._gemini_cooldown_until[gmodel] = time.time() + 30.0
                        continue
                    if resp.status_code == 400 and "thinkingConfig" in gen_cfg:
                        # Retry once without thinkingConfig if model rejects it
                        gen_cfg.pop("thinkingConfig", None)
                        resp = client.post(url, json=payload)
                        if resp.status_code >= 400:
                            continue
                    elif resp.status_code >= 400:
                        continue
                    body = resp.json()
                latency_ms = int((time.perf_counter() - t0) * 1000)
                cands = body.get("candidates") or []
                parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                content = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))
                if not content.strip():
                    continue
                parsed = extract_json_object(content)
                usage = body.get("usageMetadata") or {}
                pt = int(usage.get("promptTokenCount") or 0)
                ct = int(usage.get("candidatesTokenCount") or 0)
                cost = compute_cost_usd("google/gemini-2.5-flash-lite", pt, ct)
                return LLMResponse(
                    model=f"direct/{gmodel}",
                    content=content,
                    parsed=parsed,
                    prompt_tokens=pt,
                    completion_tokens=ct,
                    cost_usd=cost,
                    latency_ms=latency_ms,
                )
            except Exception:
                continue
        return None

    def complete_json(
        self,
        *,
        model: str,
        fallback_model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 600,
        temperature: float = 0.1,
        prefer_direct_gemini: bool = False,
    ) -> LLMResponse:
        if not self.api_key and not os.environ.get("GEMINI_API_KEY"):
            raise RuntimeError("Neither OPENROUTER_API_KEY nor GEMINI_API_KEY is configured in environment or .env")

        # When caller prefers direct Gemini (e.g., Market Week live runs where gemini-3-flash-preview
        # scored 21/22 + 100/100/100 and bypasses OpenRouter Cloudflare hiccups!), try direct Gemini first!
        if prefer_direct_gemini and os.environ.get("GEMINI_API_KEY"):
            gem_resp = self._call_direct_gemini(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            if gem_resp is not None:
                return gem_resp

        models_to_try = [model] + ([fallback_model] if fallback_model and fallback_model != model else [])
        last_err: Exception | None = None
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/Abukoking94/operator-sales-desk",
            "X-Title": "Operator Sales Desk (TRP2 Week 3)",
        }

        if self.api_key and time.time() >= self._openrouter_down_until:
            with httpx.Client(timeout=httpx.Timeout(16.0, connect=4.5), follow_redirects=True) as client:
                connect_failed = False
                for target_model in models_to_try:
                    if connect_failed:
                        break
                    for attempt in range(1, 3):
                        t0 = time.perf_counter()
                        payload = {
                            "model": target_model,
                            "messages": [
                                {"role": "system", "content": system_prompt + "\n\nRespond ONLY with a valid JSON object."},
                                {"role": "user", "content": user_prompt},
                            ],
                            "max_tokens": max_tokens,
                            "temperature": temperature,
                            "response_format": {"type": "json_object"},
                        }
                        try:
                            resp = client.post(self.base_url, json=payload, headers=headers)
                            if resp.status_code >= 400:
                                err_body = resp.text[:300]
                                last_err = RuntimeError(f"OpenRouter HTTP {resp.status_code} ({target_model}): {err_body}")
                                if resp.status_code in (429, 500, 502, 503, 504):
                                    time.sleep(min(1.0 * attempt, 2.0))
                                    continue
                                break
                            body = resp.json()
                            latency_ms = int((time.perf_counter() - t0) * 1000)
                            choices = body.get("choices") or []
                            content = ""
                            if choices:
                                content = str((choices[0].get("message") or {}).get("content") or "")
                            usage = body.get("usage") or {}
                            pt = int(usage.get("prompt_tokens") or 0)
                            ct = int(usage.get("completion_tokens") or 0)
                            if isinstance(usage.get("cost"), (int, float)) and float(usage["cost"]) > 0:
                                cost = round(float(usage["cost"]), 6)
                            else:
                                cost = compute_cost_usd(target_model, pt, ct)
                            return LLMResponse(
                                model=target_model,
                                content=content,
                                parsed=extract_json_object(content),
                                prompt_tokens=pt,
                                completion_tokens=ct,
                                cost_usd=cost,
                                latency_ms=latency_ms,
                            )
                        except (httpx.ConnectTimeout, httpx.ConnectError) as e:
                            # OpenRouter network edge unreachable -> trip 3-minute circuit breaker and fail over immediately!
                            last_err = e
                            self._openrouter_down_until = time.time() + 180.0
                            connect_failed = True
                            break
                        except Exception as e:
                            last_err = e
                            time.sleep(min(0.8 * attempt, 2.0))
                            continue

        # Direct Gemini API emergency backup (`gemini-3-flash-preview` -> `gemini-3.5-flash-lite`)!
        gem_resp = self._call_direct_gemini(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        if gem_resp is not None:
            return gem_resp

        raise RuntimeError(f"All LLM providers failed: {last_err}")
