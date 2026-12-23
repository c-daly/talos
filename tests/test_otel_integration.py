"""Talos execution exports diagnostic events without changing local recording."""

import os
from pathlib import Path
import subprocess
import sys
from textwrap import dedent

import pytest


@pytest.mark.unit
def test_standalone_telemetry_session_exports_scenario_and_actuator_metrics():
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
                from talos import telemetry_session
                from talos.scenarios.pick_and_place import PickAndPlaceScenario

                with telemetry_session():
                    scenario = PickAndPlaceScenario()
                    success, actions = scenario.execute_pick_and_place("cup", "shelf")
                    assert success and actions
                    assert scenario.telemetry.get_event_count() > 0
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
    assert "talos.scenario.pick_and_place" in result.stdout
    assert "talos.actuator.event" in result.stdout
    assert "talos.actuator.events" in result.stdout
    assert "qualification-talos" in result.stdout
