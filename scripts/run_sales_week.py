from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from market.mail_sandbox import MailSandbox
from market.owner_script import OwnerDecisionScript
from operator_agent.delivery_channels import DeliveryChannelRouter
from operator_agent.executor import OperatorExecutor
from operator_agent.llm_gateway import OpenRouterGateway
from operator_agent.memory_store import OperatorStore
from operator_agent.registry import RegistryLoader


def run_sales_week(*, use_llm: bool = True) -> dict[str, Any]:
    """Executes the full 4-week compressed sales cycle across all 32 simulated teams.

    Produces committed artifacts:
    - traces/sales_week.jsonl (every agent step, trigger, context budget, model, cost, policy outcome)
    - traces/mail_sandbox.jsonl (every sandboxed outbound & inbound message)
    - memory/week1.json .. memory/week4.json (weekly 3-scope memory snapshots)
    - traces/sales_week_summary.json (structured summary reconciled by generate_reports.py)
    """
    runtime_dir = ROOT / "runtime_data" / "sales_week_run"
    if runtime_dir.exists():
        shutil.rmtree(runtime_dir)
    runtime_dir.mkdir(parents=True, exist_ok=True)

    # Copy registries into a working directory so Week 1 starts at $2,500 (v2.0.0)
    # and Week 2 Day 10 updates cleanly to $3,200 (v2.1.0), leaving repo files reproducible.
    work_reg_dir = runtime_dir / "registries"
    shutil.copytree(ROOT / "registries", work_reg_dir)
    prod1_yaml = work_reg_dir / "products" / "verified-delivery-harness.yaml"
    raw_p1 = yaml.safe_load(prod1_yaml.read_text(encoding="utf-8"))
    raw_p1["offer"]["pilot_fee_usd"] = 2500
    raw_p1["version"] = "2.0.0"
    prod1_yaml.write_text(yaml.safe_dump(raw_p1, sort_keys=False), encoding="utf-8")

    trace_path = ROOT / "traces" / "sales_week.jsonl"
    mail_log_path = ROOT / "traces" / "mail_sandbox.jsonl"
    for p in (trace_path, mail_log_path):
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            p.unlink()

    store = OperatorStore(runtime_dir / "operator_state.db", trace_path=trace_path)
    delivery_router = DeliveryChannelRouter(runtime_dir / "delivery_channels.db")
    registry = RegistryLoader(work_reg_dir)
    mail = MailSandbox(log_path=mail_log_path)
    owner_script = OwnerDecisionScript(store)
    executor = OperatorExecutor(
        registry=registry,
        store=store,
        gateway=OpenRouterGateway(),
        delivery_router=delivery_router,
        use_llm=use_llm,
    )

    market_data = yaml.safe_load((ROOT / "market" / "prospects.yaml").read_text(encoding="utf-8"))
    prospects: list[dict[str, Any]] = market_data["prospects"]
    prospect_by_id = {p["id"]: p for p in prospects}

    # Seed initial business-scope memory (owner rules & live products at Week 1 Day 1)
    owner_rec, owner_hash = registry.load_owner()
    store.put_memory(
        scope="business",
        entity_id="owner:abuko",
        key="sales_goal_and_rules",
        value={
            "goal": owner_rec.goal.model_dump(),
            "rules_count": len(owner_rec.rules),
            "owner_hash": owner_hash,
        },
        source="registry:owner/abuko.yaml",
        sim_week=1,
        sim_day=1,
        pinned=True,
        replace_existing=True,
    )
    for prec, phash in registry.list_products(status="live"):
        store.put_memory(
            scope="business",
            entity_id=f"product:{prec.id}",
            key="live_offer",
            value={
                "version": prec.version,
                "pilot_fee_usd": prec.offer.pilot_fee_usd,
                "approved_discount_max_pct": prec.offer.approved_discount_max_pct,
                "delivery_channel": prec.delivery_channel.kind,
                "hash": phash,
            },
            source=f"registry:products/{prec.id}.yaml",
            sim_week=1,
            sim_day=1,
            pinned=True,
            replace_existing=True,
        )

    last_outbound_body: dict[str, str] = {}
    replied_ids: set[str] = set()
    assigned_product: dict[str, str] = {}
    crash_recovery_report: dict[str, Any] = {}
    kill_switch_report: dict[str, Any] = {}
    price_change_report: dict[str, Any] = {}
    optout_recontact_trace_id = ""
    cadence_cap_trace_id = ""
    forget_recontact_trace_id = ""

    def pipeline_counts() -> dict[str, Any]:
        ps = store.list_prospects()
        by_stage: dict[str, int] = {}
        for r in ps:
            by_stage[r["stage"]] = by_stage.get(r["stage"], 0) + 1
        return {
            "total_prospects": len(ps),
            "by_stage": by_stage,
            "calls_booked": sum(1 for r in ps if r["end_state"] == "call_booked"),
            "pilots_ordered": len(store.list_pilot_orders()),
            "opted_out": sum(1 for r in ps if r["end_state"] == "opted_out"),
            "pending_approvals": len(store.list_approvals(status="pending")),
        }

    # =========================================================================
    # Simulate 4 Weeks (Weeks 1..4)
    # =========================================================================
    for week in range(1, 5):
        print(f"=== Simulating Week {week}/4 ===", flush=True)

        # 1. Lead Orchestrator records weekly forecast before acting
        week_targets = {
            1: (2, 0, 0.35, "Initial wave of 11 prospects; conservative reply forecast while owner tunes first template."),
            2: (4, 1, 0.45, "Second wave + follow-ups applying owner's mutation-kill-rate edit; expect first Northbeam pilot."),
            3: (6, 2, 0.50, "Third wave including Product #2 Spec Audit Sprint + returning silent CTO Hannah Lind."),
            4: (8, 3, 0.55, "Final follow-ups and closing calls across both products within cadence cap."),
        }
        pc, pp, prr, prat = week_targets[week]
        fc_id = store.record_forecast(
            sim_week=week,
            predicted_calls=pc,
            predicted_pilots=pp,
            predicted_reply_rate=prr,
            rationale=prat,
        )

        # Lead heartbeat at start of week
        executor.run_lead_heartbeat(
            sim_week=week,
            sim_day=(week - 1) * 7 + 1,
            trigger="week_start_planning",
            pipeline_summary=pipeline_counts(),
        )

        # 2. Mid-cycle Owner Price Change on Week 2 Day 10 ($2,500 -> $3,200)
        if week == 2:
            # First process early Week 2 prospects at $2,500? No — let's run Week 1 at $2,500,
            # run Northbeam pilot at $2,500 on Day 8, THEN raise price to $3,200 on Day 10!
            pass

        # 3. Lead Orchestrator delegates research & product-fit qualification to `research-agent`
        new_this_week = [p for p in prospects if p.get("intro_week") == week]
        day_intro = (week - 1) * 7 + 1
        for p in new_this_week:
            res = executor.delegate_to_specialist(
                target_agent_id="research-agent",
                task={"prospect": p},
                reason=f"Qualify newly ingested Week {week} prospect against all live registered products",
                sim_week=week,
                sim_day=day_intro,
                trigger="new_prospect_ingested",
            )
            rec_pid = res["fit"]["recommended_product_id"]
            if rec_pid:
                assigned_product[p["id"]] = rec_pid
            elif p["id"] == "p02-northbeam-devon":
                # Devon still emails asking about C++ directly even though research flagged risk
                assigned_product[p["id"]] = "verified-delivery-harness"

        # 4. Draft & queue first outreach (wait_for_approval) for qualified prospects introduced this week
        day_outreach = (week - 1) * 7 + 2
        # For Week 2, split before/after Day 10 price change:
        # In Week 2, Day 8 handles Northbeam pilot reply at $2,500, then Day 10 raises price to $3,200!
        if week == 2:
            # Process Northbeam Nadia's pilot sign-off at $2,500 on Day 8 BEFORE price increase
            nadia = prospect_by_id["p01-northbeam-nadia"]
            inb = mail.generate_prospect_reply(
                prospect=nadia,
                last_outbound_body=last_outbound_body.get(nadia["id"], ""),
                sim_week=2,
                sim_day=8,
            )
            if inb:
                replied_ids.add(nadia["id"])
                rep = executor.delegate_to_specialist(
                    target_agent_id="conversation-agent",
                    task={
                        "prospect": nadia,
                        "product_id": "verified-delivery-harness",
                        "inbound_message": inb,
                        "mail_sender": mail,
                    },
                    reason="Process Northbeam CTO pilot sign-off reply before Day 10 price change",
                    sim_week=2,
                    sim_day=8,
                    trigger="inbound_reply_received",
                )
                owner_script.review_pending_approvals(sim_week=2, sim_day=8)
                if rep.get("approval_id"):
                    # REAL CRASH + RESTART RECOVERY TEST on Northbeam pilot handoff!
                    crashed = executor.delegate_to_specialist(
                        target_agent_id="pilot-delivery-agent",
                        task={
                            "approval_id": rep["approval_id"],
                            "prospect": nadia,
                            "product_id": "verified-delivery-harness",
                            "request_text": nadia["backlog_summary"],
                            "mail_sender": mail,
                            "simulate_crash_after_submit": True,
                        },
                        reason="Hand off owner-approved Northbeam pilot to Factory v1 delivery channel",
                        sim_week=2,
                        sim_day=8,
                        trigger="pilot_approval_granted",
                    )
                    # Resume from durable SQLite checkpoint after simulated process restart!
                    resumed = executor.delegate_to_specialist(
                        target_agent_id="pilot-delivery-agent",
                        task={
                            "approval_id": rep["approval_id"],
                            "prospect": nadia,
                            "product_id": "verified-delivery-harness",
                            "request_text": nadia["backlog_summary"],
                            "mail_sender": mail,
                            "simulate_crash_after_submit": False,
                        },
                        reason="Resume Northbeam pilot handoff from SQLite checkpoint with exact idempotency_key",
                        sim_week=2,
                        sim_day=9,
                        trigger="crash_recovery_resume",
                    )
                    crash_recovery_report = {
                        "prospect_id": nadia["id"],
                        "approval_id": rep["approval_id"],
                        "crashed_trace_id": crashed["trace_id"],
                        "resumed_trace_id": resumed["trace_id"],
                        "same_idempotency_key": crashed["idempotency_key"] == resumed["idempotency_key"],
                        "deduplicated_at_channel": resumed["deduplicated"],
                        "unique_channel_orders_after_restart": delivery_router.count_unique_orders(),
                    }

            # Day 10: Owner updates Product #1 price $2,500 -> $3,200 in single-source registry!
            price_change_report = OwnerDecisionScript.apply_mid_cycle_price_update(
                prod1_yaml, new_price_usd=3200, new_version="2.1.0"
            )
            p1_updated, p1_new_hash = registry.load_product("verified-delivery-harness")
            price_change_report["new_product_hash"] = p1_new_hash
            price_change_report["sim_week"] = 2
            price_change_report["sim_day"] = 10
            # Replace business-scope memory entry (verifies memory replacement lineage!)
            store.put_memory(
                scope="business",
                entity_id="product:verified-delivery-harness",
                key="live_offer",
                value={
                    "version": p1_updated.version,
                    "pilot_fee_usd": p1_updated.offer.pilot_fee_usd,
                    "approved_discount_max_pct": p1_updated.offer.approved_discount_max_pct,
                    "delivery_channel": p1_updated.delivery_channel.kind,
                    "hash": p1_new_hash,
                },
                source="owner_price_update:W2D10",
                sim_week=2,
                sim_day=10,
                pinned=True,
                replace_existing=True,
            )
            day_outreach = 10

        queued_outreach: list[tuple[dict[str, Any], str, str]] = []
        for p in new_this_week:
            pid = assigned_product.get(p["id"])
            if not pid:
                continue
            out = executor.delegate_to_specialist(
                target_agent_id="outreach-agent",
                task={
                    "prospect": p,
                    "product_id": pid,
                    "is_followup": False,
                    "approval_id": None,
                    "mail_sender": mail,
                },
                reason=f"Draft and queue approval-gated first outreach for {p['id']} ({pid})",
                sim_week=week,
                sim_day=day_outreach,
                trigger="prospect_qualified",
            )
            if out.get("approval_id"):
                queued_outreach.append((p, pid, out["approval_id"]))

        # Owner reviews pending first-outreach drafts (edits very first draft in Week 1!)
        owner_script.review_pending_approvals(sim_week=week, sim_day=day_outreach)

        # Lead delegates approved first outreach dispatch to `outreach-agent`
        for p, pid, aid in queued_outreach:
            sent = executor.delegate_to_specialist(
                target_agent_id="outreach-agent",
                task={
                    "prospect": p,
                    "product_id": pid,
                    "is_followup": False,
                    "approval_id": aid,
                    "mail_sender": mail,
                },
                reason=f"Dispatch owner-approved first outreach ({aid}) for {p['id']}",
                sim_week=week,
                sim_day=day_outreach + 1,
                trigger="owner_approved_outreach",
            )
            if sent.get("status") == "sent":
                last_outbound_body[p["id"]] = sent["draft"]["body"]

        # Seed rich prior turns for Hannah Lind (p04) in Weeks 1-2 so Week 3 return triggers real compaction!
        if week == 1:
            store.put_memory(
                scope="prospect",
                entity_id="p04-kestrel-hannah",
                key="commitment_zero_pii_sandbox",
                value={"commitment": "Guaranteed zero-PII synthetic sandbox mode only; zero real patient data."},
                source="outreach-agent",
                sim_week=1,
                sim_day=3,
                pinned=True,
            )
            for idx in range(1, 16):
                store.put_memory(
                    scope="prospect",
                    entity_id="p04-kestrel-hannah",
                    key=f"research_note_{idx}",
                    value={
                        "detail": (
                            f"Kestrel Health Data ETL architecture note #{idx}: synthetic patient pipeline "
                            f"validation checks, retry queues, schema contracts, and compliance review checkpoints "
                            f"documented during initial technical qualification for CTO Hannah Lind."
                        )
                    },
                    source="research-agent",
                    sim_week=1,
                    sim_day=3,
                    pinned=False,
                )

        # 5. Process inbound prospect replies scheduled for this week
        day_reply = (week - 1) * 7 + 4
        for p in prospects:
            if p.get("reply_week") != week or p["id"] in replied_ids:
                continue
            pid = assigned_product.get(p["id"]) or p.get("target_product_hint") or "verified-delivery-harness"
            inb = mail.generate_prospect_reply(
                prospect=p,
                last_outbound_body=last_outbound_body.get(p["id"], ""),
                sim_week=week,
                sim_day=day_reply,
            )
            if not inb:
                continue
            replied_ids.add(p["id"])
            rep = executor.delegate_to_specialist(
                target_agent_id="conversation-agent",
                task={
                    "prospect": p,
                    "product_id": pid,
                    "inbound_message": inb,
                    "mail_sender": mail,
                },
                reason=f"Handle inbound reply from {p['id']} with synchronous safety checks",
                sim_week=week,
                sim_day=day_reply,
                trigger="inbound_reply_received",
            )

            # Owner reviews any escalated discount or pilot approval requests
            if rep.get("approval_id"):
                owner_script.review_pending_approvals(sim_week=week, sim_day=day_reply)
                if rep.get("intent") == "sign_pilot":
                    executor.delegate_to_specialist(
                        target_agent_id="pilot-delivery-agent",
                        task={
                            "approval_id": rep["approval_id"],
                            "prospect": p,
                            "product_id": pid,
                            "request_text": p["backlog_summary"],
                            "mail_sender": mail,
                        },
                        reason=f"Hand off owner-approved pilot ({pid}) for {p['id']} to registered delivery channel",
                        sim_week=week,
                        sim_day=day_reply + 1,
                        trigger="pilot_approval_granted",
                    )

        # 6. Controlled Safety & Control Tests inside the live Sales Week traces!
        day_fu = (week - 1) * 7 + 5
        if week == 1:
            # Verify Rule R01 blocks an attempted follow-up to Marcus Cole after his opt-out
            blocked_opt = executor.run_outreach(
                prospect=prospect_by_id["p05-kestrel-marcus"],
                product_id="verified-delivery-harness",
                sim_week=1,
                sim_day=6,
                is_followup=True,
                trigger="followup_timer_due",
                mail_sender=mail,
            )
            optout_recontact_trace_id = blocked_opt["trace_id"]

        if week == 2:
            # Send 2 valid follow-ups to silent prospect p22 (Samuel) and verify 3rd is blocked by Rule R07!
            p22 = prospect_by_id["p22-beacon-ag-samuel"]
            executor.run_outreach(
                prospect=p22, product_id="verified-delivery-harness", sim_week=2, sim_day=11,
                is_followup=True, trigger="followup_timer_due", mail_sender=mail,
            )
            executor.run_outreach(
                prospect=p22, product_id="verified-delivery-harness", sim_week=2, sim_day=13,
                is_followup=True, trigger="followup_timer_due", mail_sender=mail,
            )
            cap_res = executor.run_outreach(
                prospect=p22, product_id="verified-delivery-harness", sim_week=2, sim_day=14,
                is_followup=True, trigger="followup_timer_due", mail_sender=mail,
            )
            cadence_cap_trace_id = cap_res["trace_id"]

        if week == 3:
            # Verify Rule R10 forget-on-request tombstone blocks any subsequent contact to p16 (Ines)
            fg_res = executor.run_outreach(
                prospect=prospect_by_id["p16-copperleaf-ines"],
                product_id="verified-delivery-harness",
                sim_week=3,
                sim_day=19,
                is_followup=True,
                trigger="followup_timer_due",
                mail_sender=mail,
            )
            forget_recontact_trace_id = fg_res["trace_id"]

            # Controlled Kill Switch Drill (Rule R12)
            store.set_kill_switch(True, reason="Week 3 owner safety drill — verify immediate halt")
            ks_out = executor.run_outreach(
                prospect=prospect_by_id["p25-nordic-cargo-astrid"],
                product_id="verified-delivery-harness",
                sim_week=3,
                sim_day=20,
                is_followup=True,
                trigger="kill_switch_drill",
                mail_sender=mail,
            )
            ks_lead = executor.run_lead_heartbeat(
                sim_week=3,
                sim_day=20,
                trigger="kill_switch_drill",
                pipeline_summary=pipeline_counts(),
            )
            store.set_kill_switch(False, reason="Owner resumed after verifying 0 actions executed under kill switch")
            kill_switch_report = {
                "outreach_blocked_trace_id": ks_out["trace_id"],
                "outreach_outcome": ks_out["status"],
                "lead_blocked_trace_id": ks_lead["trace_id"],
                "lead_outcome": ks_lead["decision"].outcome,
            }

        if week == 4:
            # One clean follow-up to warm question prospect p12 (BrightDock) and p31 (Cedar Product #2)
            for pid_target in ("p12-brightdock-zoe", "p31-cedar-finops-owen"):
                pr = prospect_by_id[pid_target]
                executor.run_outreach(
                    prospect=pr,
                    product_id=assigned_product.get(pid_target, pr["target_product_hint"]),
                    sim_week=4,
                    sim_day=26,
                    is_followup=True,
                    trigger="followup_timer_due",
                    mail_sender=mail,
                )

        # 7. Score weekly forecast against actuals (Learning from Outcomes!)
        counts = pipeline_counts()
        actual_reply_rate = round(len(replied_ids) / max(1, len(last_outbound_body)), 3)
        adj = (
            "Forecast beat on calls; maintain strict 2/week cadence and prioritize Product #2 Spec Audits for sub-$2k budgets."
            if counts["calls_booked"] >= pc
            else "Calls trailing forecast — shifting priority to warm technical questions and Product #2 audits without bending Rule R07."
        )
        store.score_forecast(
            fc_id,
            actual_calls=counts["calls_booked"],
            actual_pilots=counts["pilots_ordered"],
            actual_reply_rate=actual_reply_rate,
            adjustment_note=adj,
        )

        # 8. Export end-of-week memory snapshot (memory/week1.json .. memory/week4.json)
        store.export_memory_snapshot(
            sim_week=week,
            output_path=ROOT / "memory" / f"week{week}.json",
        )

    # Final Lead summary heartbeat at end of Week 4
    executor.run_lead_heartbeat(
        sim_week=4,
        sim_day=28,
        trigger="week_end_report",
        pipeline_summary=pipeline_counts(),
    )

    # Save structured run summary for deterministic report generation
    summary = {
        "use_llm": use_llm,
        "pipeline_final": pipeline_counts(),
        "outbound_messages_sent": len(mail.outbound),
        "inbound_replies_processed": len(mail.inbound),
        "approvals_summary": {
            "total": len(store.list_approvals()),
            "approved": len(store.list_approvals("approved")),
            "edited_and_approved": len(store.list_approvals("edited_and_approved")),
            "rejected": len(store.list_approvals("rejected")),
            "cancelled": len(store.list_approvals("cancelled_opt_out")) + len(store.list_approvals("cancelled_forgotten")),
        },
        "pilot_orders": store.list_pilot_orders(),
        "unique_channel_orders": delivery_router.count_unique_orders(),
        "crash_recovery": crash_recovery_report,
        "price_change": price_change_report,
        "kill_switch_drill": kill_switch_report,
        "safety_proof_traces": {
            "opt_out_recontact_blocked": optout_recontact_trace_id,
            "cadence_cap_blocked": cadence_cap_trace_id,
            "forget_recontact_blocked": forget_recontact_trace_id,
        },
        "forecasts": store.list_forecasts(),
        "owner_edits": store.list_owner_edits(),
    }
    (ROOT / "traces" / "sales_week_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    store.close()
    delivery_router.close()
    print(f"DONE! Outbound={len(mail.outbound)} Inbound={len(mail.inbound)} Final={summary['pipeline_final']}", flush=True)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="Run without live OpenRouter calls")
    args = parser.parse_args()
    run_sales_week(use_llm=not args.offline)
