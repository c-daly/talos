"""Talos execution exports diagnostic events without changing local recording."""

import json
import os
from collections import Counter
from pathlib import Path
import subprocess
import sys
from textwrap import dedent

import pytest


@pytest.mark.unit
def test_standalone_telemetry_session_exports_scenario_and_actuator_metrics() -> None:
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("OTEL_")
    }
    env.update(
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "",
            "OTEL_CONSOLE_EXPORT": "true",
            "OTEL_SERVICE_NAME": "qualification-talos",
        }
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            dedent(
                """
                import json
                from collections import Counter

                from talos import telemetry_session
                from talos.scenarios.pick_and_place import PickAndPlaceScenario

                with telemetry_session():
                    scenario = PickAndPlaceScenario()
                    success, actions = scenario.execute_pick_and_place("cup", "shelf")
                    assert success and actions
                    assert scenario.telemetry.get_event_count() > 0
                    print(json.dumps({
                        "local_event_count": scenario.telemetry.get_event_count(),
                        "local_event_types": Counter(
                            event.event_type.value for event in scenario.telemetry.get_events()
                        ),
                    }), flush=True)
                """
            ),
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    # Console exporters write consecutive JSON documents rather than JSONL.
    decoder = json.JSONDecoder()
    documents = []
    remaining = result.stdout.lstrip()
    while remaining:
        document, offset = decoder.raw_decode(remaining)
        documents.append(document)
        remaining = remaining[offset:].lstrip()

    [local] = [doc for doc in documents if "local_event_count" in doc]
    assert local["local_event_count"] == sum(local["local_event_types"].values()) > 0
    [span] = [
        doc for doc in documents if doc.get("name") == "talos.scenario.pick_and_place"
    ]
    assert span["resource"]["attributes"]["service.name"] == "qualification-talos"
    assert len(span["events"]) == local["local_event_count"]
    assert all(event["name"] == "talos.actuator.event" for event in span["events"])
    assert all(
        set(event["attributes"]) == {"event.type", "actuator.name"}
        for event in span["events"]
    )
    assert (
        Counter(event["attributes"]["event.type"] for event in span["events"])
        == local["local_event_types"]
    )

    [counter] = [
        metric
        for doc in documents
        for resource in doc.get("resource_metrics", [])
        if resource["resource"]["attributes"]["service.name"] == "qualification-talos"
        for scope in resource["scope_metrics"]
        for metric in scope["metrics"]
        if metric["name"] == "talos.actuator.events"
    ]
    points = counter["data"]["data_points"]
    assert all(set(point["attributes"]) == {"event.type"} for point in points)
    assert sum(point["value"] for point in points) == local["local_event_count"]
    assert {
        point["attributes"]["event.type"]: point["value"] for point in points
    } == local["local_event_types"]
