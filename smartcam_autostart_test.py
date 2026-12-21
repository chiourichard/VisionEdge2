import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from visionedge_boot import install_startup_retry, terminate
from install_smartcam_autostart import unit_text


class BootTests(unittest.TestCase):
    def edge(self, outcomes, alive=False, fresh=False, enabled=True):
        return SimpleNamespace(cfg=SimpleNamespace(auto_start=enabled),
            start=Mock(side_effect=outcomes), thread=SimpleNamespace(is_alive=lambda: alive),
            status=lambda: {'frame_fresh': fresh, 'error': 'camera unavailable'})

    def test_async_failures_retry_only_initial_start(self):
        edge = self.edge([{'success': True}] * 6)
        original, sleep = edge.start, Mock()
        install_startup_retry(edge, sleep)
        self.assertFalse(edge.start()['success'])
        self.assertEqual(original.call_count, 6)
        self.assertIs(edge.start, original)
        self.assertEqual(sleep.call_count, 5)

    def test_first_frame_ready(self):
        edge = self.edge([{'success': True}], alive=True, fresh=True)
        sleep = Mock()
        install_startup_retry(edge, sleep)
        self.assertTrue(edge.start()['success'])
        sleep.assert_not_called()

    def test_never_duplicate_live_thread(self):
        edge = self.edge([{'success': True}], alive=True)
        original, sleep = edge.start, Mock()
        install_startup_retry(edge, sleep)
        edge.start()
        original.assert_called_once()
        self.assertEqual(sleep.call_count, 30)

    def test_disabled_preserved(self):
        edge = self.edge([], enabled=False)
        original = edge.start
        install_startup_retry(edge)
        self.assertIs(edge.start, original)

    def test_unit_paths_and_shutdown(self):
        text = unit_text('/data/VisionEdge', '/usr/bin/python3')
        self.assertIn('KillMode=mixed', text)
        self.assertIn('RequiresMountsFor=/data/VisionEdge', text)
        self.assertIn('Restart=on-failure', text)
        with self.assertRaises(ValueError):
            unit_text('/data/bad%path', '/usr/bin/python3')
        with patch('visionedge_boot.signal.signal'):
            with self.assertRaises(SystemExit) as exc:
                terminate(15, None)
            self.assertEqual(exc.exception.code, 0)


if __name__ == '__main__':
    unittest.main()
