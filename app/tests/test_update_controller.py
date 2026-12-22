"""Exercise the Tk controller offline. Background work completes before the next tick."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import ANY, Mock, patch

import arena_update_controller as controller
from arena_update_controller import update


def inline_thread(*, target, args=(), daemon):
    return Mock(start=lambda: target(*args))


class UpdateControllerTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stage = base / ".arena-update-test1234"
        self.stage.mkdir()
        self.enterContext(patch.object(controller, "Thread", inline_thread))
        self.clock = self.enterContext(patch.object(controller, "time")).monotonic
        self.clock.return_value = 0
        dialog = self.enterContext(patch.object(controller, "UpdateDialog"))
        self.dialog = dialog.return_value
        self.data = dict(version=update.VERSION, revision=update.REVISION + 1, notes="更新说明",
                         exe={"size": 100}, art={"size": 50})
        self.latest = update.display_version(self.data["version"], self.data["revision"])
        self.check = self.enterContext(patch.object(update, "check", return_value=(self.data, b"feed")))
        self.art = self.enterContext(patch.object(update, "missing_art", return_value=False))
        self.prepare = self.enterContext(patch.object(update, "prepare", return_value=self.stage))
        self.cleanup = self.enterContext(patch.object(update, "cleanup"))
        self.start = self.enterContext(patch.object(update, "start_worker"))
        self.worker = self.start.return_value
        self.worker.poll.return_value = None
        self.busy = Mock(return_value=False)
        self.quit = Mock()
        self.app = controller.UpdateController(Mock(), busy=self.busy, quit_app=self.quit)
        self.app.root.winfo_viewable.return_value = False
        self.app.exe = base / "ArenaDraftCompanion.exe"
        self.app.frozen = True
        self.callbacks = dialog.call_args.kwargs

    def scheduled_check(self):
        self.clock.return_value = self.app.next_check
        self.app.tick()
        self.app.tick()

    def offer(self):
        self.app.manual()
        self.app.tick()
        self.assertEqual(self.app.state, "offer")

    def test_automatic_offer_waits_for_match_and_includes_missing_art(self):
        self.busy.return_value = True
        self.art.return_value = True
        self.clock.return_value = 11
        self.app.tick()
        self.check.assert_not_called()
        self.assertEqual(self.app.next_check, 12)
        self.scheduled_check()
        self.assertEqual(self.app.next_check, 12 + 6 * 3600)
        self.assertEqual(self.app.state, "pending")
        self.assertEqual(self.dialog.mock_calls, [])
        self.busy.return_value = False
        self.app.tick()
        self.dialog.show_offer.assert_called_once_with(self.app.current, self.latest, "更新说明", 150)
        self.prepare.assert_not_called()

    def test_later_silences_same_revision_only_and_manual_check_still_works(self):
        self.scheduled_check()
        self.callbacks["on_close"]()
        self.scheduled_check()
        self.assertEqual(self.app.state, "idle")
        self.assertEqual(self.dialog.show_offer.call_count, 1)
        self.offer()
        self.callbacks["on_close"]()
        self.data["revision"] += 1
        self.scheduled_check()
        self.assertEqual(self.dialog.show_offer.call_count, 3)
        self.assertNotEqual(self.latest, self.app.latest)

    def test_manual_check_reuses_inflight_check_and_ignores_dismissed_result(self):
        self.clock.return_value = self.app.next_check
        self.app.tick()
        self.app.manual()
        self.dialog.show_checking.assert_called_once_with(self.app.current)
        self.check.assert_called_once_with()
        self.callbacks["on_close"]()
        self.check.return_value = (dict(self.data, revision=update.REVISION), b"current")
        self.app.manual()
        self.app.tick()
        self.dialog.show_offer.assert_not_called()
        self.dialog.show_current.assert_called_once_with(self.app.current)

    def test_background_error_is_silent_and_manual_retry_recovers(self):
        self.check.side_effect = update.UpdateError("网络不可用")
        self.scheduled_check()
        self.dialog.show_error.assert_not_called()
        self.app.manual()
        self.app.tick()
        self.dialog.show_error.assert_called_once_with("网络不可用")
        self.check.side_effect = None
        self.callbacks["on_retry"]()
        self.app.tick()
        self.assertEqual(self.app.state, "offer")

    def test_progress_then_wait_for_idle_and_armed_before_quitting(self):
        def download(exe, raw, token, progress):
            progress(10, 100)
            progress(70, 100)
            self.app.tick()
            self.dialog.show_progress.assert_called_with(70, 100)
            return self.stage

        self.offer()
        self.prepare.side_effect = download
        self.busy.return_value = True
        self.callbacks["on_install"]()
        self.callbacks["on_install"]()
        self.prepare.assert_called_once_with(self.app.exe, b"feed", self.app.token, ANY)
        self.app.tick()
        self.assertEqual(self.app.state, "waiting")
        self.start.assert_not_called()
        self.busy.return_value = False
        self.app.tick()
        self.start.assert_called_once_with(self.stage, self.app.exe, True)
        self.app.tick()
        self.quit.assert_not_called()
        self.assertFalse((self.stage / "go").exists())
        (self.stage / "armed").touch()
        self.app.tick()
        self.assertTrue((self.stage / "go").exists())
        self.dialog.close.assert_called_once_with()
        self.quit.assert_called_once_with()
        self.app.dismiss()
        self.assertEqual(self.app.state, "restarting")
        self.cleanup.assert_not_called()

    def test_cancel_with_ready_event_in_queue_discards_old_download(self):
        self.offer()
        self.callbacks["on_install"]()
        old_token = self.app.token
        self.callbacks["on_cancel"]()
        self.assertTrue(old_token.is_set())
        self.offer()
        self.cleanup.assert_called_once_with(self.stage)
        self.start.assert_not_called()

    def test_cancel_during_wait_does_not_resume_after_match(self):
        self.offer()
        self.busy.return_value = True
        self.app.install()
        self.app.tick()
        self.callbacks["on_close"]()
        self.busy.return_value = False
        self.app.tick()
        self.cleanup.assert_called_once_with(self.stage)
        self.start.assert_not_called()
        self.quit.assert_not_called()

    def test_busy_again_during_verification_prevents_handoff(self):
        self.offer()
        self.app.install()
        self.app.tick()
        self.busy.return_value = True
        (self.stage / "armed").touch()
        self.worker.poll.side_effect = [None, 1]
        self.app.tick()
        self.assertFalse((self.stage / "go").exists())
        self.quit.assert_not_called()
        self.cleanup.assert_called_once_with(self.stage)
        self.dialog.show_error.assert_called_once()

    def test_verification_timeout_does_not_confirm_install(self):
        self.offer()
        self.app.install()
        self.app.tick()
        self.clock.return_value = self.app.deadline + 1
        self.worker.poll.side_effect = [None, 1]
        self.app.tick()
        self.dialog.show_error.assert_called_once()
        self.cleanup.assert_called_once_with(self.stage)
        self.assertFalse((self.stage / "go").exists())
        self.quit.assert_not_called()

    def test_cancel_while_installer_is_armed_removes_permission_to_proceed(self):
        self.offer()
        self.app.install()
        self.app.tick()
        (self.stage / "armed").touch()
        self.worker.poll.side_effect = [None, 1]
        self.callbacks["on_close"]()
        self.app.tick()
        self.assertFalse((self.stage / "armed").exists())
        self.assertFalse((self.stage / "go").exists())
        self.cleanup.assert_called_once_with(self.stage)
        self.quit.assert_not_called()

    def test_download_and_worker_launch_errors_allow_retry_without_quitting(self):
        self.offer()
        self.prepare.side_effect = update.UpdateError("下载校验失败")
        self.app.install()
        self.app.tick()
        self.dialog.show_error.assert_called_once_with("下载校验失败")
        self.start.assert_not_called()
        self.prepare.side_effect = None
        self.start.side_effect = OSError()
        self.offer()
        self.app.install()
        self.app.tick()
        self.assertEqual(self.dialog.show_error.call_count, 2)
        self.cleanup.assert_called_once_with(self.stage)
        self.quit.assert_not_called()

    def test_source_mode_allows_manual_checks_only(self):
        self.app.frozen = False
        self.scheduled_check()
        self.check.assert_not_called()
        self.offer()
        self.app.install()
        self.dialog.show_error.assert_called_once()
        self.prepare.assert_not_called()
