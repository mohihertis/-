import datetime
import time
import unittest

from mac_agent_console.companion.engine import CompanionEngine
from mac_agent_console.companion.state import CompanionState


def _to_iso(ts: float) -> str:
    return datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%SZ")


class CompanionEngineTests(unittest.TestCase):
    def test_process_turn_started_event_does_not_raise(self):
        engine = CompanionEngine()
        action = engine.process_event(
            {
                "event_id": "e-turn-started",
                "device_id": "k230-default",
                "type": "turn_started",
                "source": "turn",
                "payload": {},
            }
        )
        self.assertEqual(action.behavior, "no_action")
        self.assertEqual(action.system_state, "thinking")

    def test_cooldown_check_helpers(self):
        state = CompanionState()
        now = time.time()
        self.assertFalse(state.greeting_due(now, 10))
        self.assertFalse(state.celebration_due(now, 10))

        state.last_greeting_at = _to_iso(now - 5)
        state.last_celebration_at = _to_iso(now - 5)
        self.assertTrue(state.greeting_due(now, 10))
        self.assertTrue(state.celebration_due(now, 10))

        state.last_greeting_at = _to_iso(now - 20)
        state.last_celebration_at = _to_iso(now - 61)
        self.assertFalse(state.greeting_due(now, 10))
        self.assertFalse(state.celebration_due(now, 60))

    def test_invalid_event_is_suppressed_with_detail(self):
        engine = CompanionEngine()
        action = engine.process_event(
            {
                "event_id": "e-invalid",
                "device_id": "k230-default",
                "type": "not_a_real_event",
                "source": "turn",
                "payload": {},
            }
        )
        self.assertTrue(action.suppressed)
        self.assertEqual(action.suppression_reason, "invalid_event")
        self.assertEqual(action.suppression_detail, "事件类型不受支持")

    def test_no_action_can_sync_base_state(self):
        engine = CompanionEngine()
        action = engine.process_event(
            {
                "event_id": "e-turn-started-sync",
                "device_id": "k230-default",
                "type": "turn_started",
                "source": "turn",
                "payload": {},
            }
        )
        snapshot = engine.status()
        self.assertEqual(action.system_state, "thinking")
        self.assertEqual(snapshot["system_state"], "thinking")
        self.assertEqual(snapshot["expression"], "focused")

    def test_duplicate_event_is_marked(self):
        engine = CompanionEngine()
        event = {
            "event_id": "e-dup",
            "device_id": "k230-default",
            "type": "turn_failed",
            "source": "turn",
            "payload": {"code": "X"},
        }
        first = engine.process_event(event)
        second = engine.process_event(event)

        self.assertFalse(first.suppressed)
        self.assertTrue(second.duplicate)
        self.assertEqual(second.suppression_reason, "duplicate_event")


if __name__ == "__main__":
    unittest.main()
