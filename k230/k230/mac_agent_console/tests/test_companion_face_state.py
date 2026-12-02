import importlib.util
import time
import unittest


SPEC = importlib.util.spec_from_file_location("k230_companion_face", "/Volumes/MacSSD/02-项目/k230/k230_companion_face.py")
FACE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FACE)


class CompanionFaceTests(unittest.TestCase):
    def test_wrap_text_enforces_max_lines_and_ellipsis(self):
        text = "这是一个用于桌面陪伴的连续测试文本，包含中文和ASCII abcdefghij"
        lines = FACE.wrap_text(text, 12, 2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("…"))

    def test_system_state_compat_mapping(self):
        self.assertEqual(FACE.normalize_system_state("waiting"), "idle")
        self.assertEqual(FACE.normalize_system_state("answering"), "speaking")
        self.assertEqual(FACE.normalize_system_state("thinking"), "thinking")

    def test_invalid_system_state_fallback(self):
        self.assertEqual(FACE.normalize_system_state("not-exist"), "idle")

    def test_invalid_expression_fallback(self):
        face = FACE.CompanionFace()
        face.set_expression("bad")
        self.assertEqual(face.expression, "neutral")

    def test_play_unknown_animation_no_change(self):
        face = FACE.CompanionFace()
        face.play_animation("unknown_one")
        self.assertIsNone(face._active_animation)

    def test_error_state_backoff_and_recovery(self):
        face = FACE.CompanionFace()
        face.set_system_state("error")
        self.assertEqual(face.system_state, "error")
        self.assertEqual(face.expression, "confused")
        self.assertIsNotNone(face._active_animation)

        # 快速过期：强制开始时间到远期前，使下一次 update 触发结束
        face._active_animation["started_at"] = 0
        face.update(1_000_000)
        self.assertEqual(face.system_state, "idle")

    def test_sleeping_blocks_blink_and_wake(self):
        face = FACE.CompanionFace()
        face.set_system_state("sleeping")
        face.update(10)
        self.assertEqual(face.system_state, "sleeping")
        self.assertEqual(face._blink_until, 0)
        face.set_system_state("idle")
        self.assertIsNotNone(face._active_animation)
        self.assertEqual(face._active_animation["name"], "wake_up")


if __name__ == "__main__":
    unittest.main()
