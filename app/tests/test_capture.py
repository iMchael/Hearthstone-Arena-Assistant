import unittest
from unittest.mock import patch

from PIL import Image

from arena_capture import Client, _grab_window, grab_client


class CaptureBoundsTests(unittest.TestCase):
    @staticmethod
    def frame_at(left, top):
        def read_rect(_hwnd, pointer):
            pointer._obj.left = left
            pointer._obj.top = top
            return True

        return read_rect

    def test_native_window_image_is_cropped_to_the_client_when_contained(self):
        client = Client(1, (102, 121, 742, 481))
        raw = Image.new('RGB', (656, 404), 'black')
        raw.paste('#0b9383', (6, 21, 646, 381))
        with (patch('arena_capture.ImageGrab.grab', return_value=raw),
              patch('arena_capture.user32.GetWindowRect', side_effect=self.frame_at(96, 100))):
            result = _grab_window(client)
        self.assertEqual(result.size, (640, 360))
        self.assertEqual(result.getextrema(), ((11, 11), (147, 147), (131, 131)))

    def test_outside_native_client_needs_the_alternate_capture(self):
        client = Client(1, (102, 121, 742, 481))
        moved = Image.new('RGB', (656, 404), '#633117')
        current = Image.new('RGB', (640, 360), '#2a514e')
        with (patch('arena_capture.ImageGrab.grab', return_value=moved),
              patch('arena_capture.user32.GetWindowRect', side_effect=self.frame_at(120, 142)),
              patch('arena_capture._grab_screen', return_value=current) as alternate):
            self.assertIs(grab_client(client, window_first=True), current)
        alternate.assert_called_once_with(client)

    def test_invalid_rectangle_from_one_backend_can_use_the_other(self):
        client = Client(1, (-800, 100, -160, 460))
        current = Image.new('RGB', (640, 360), '#2a514e')
        with (patch('arena_capture._grab_screen', side_effect=ValueError('invalid rectangle')),
              patch('arena_capture._grab_window', return_value=current) as alternate):
            self.assertIs(grab_client(client), current)
        alternate.assert_called_once_with(client)

    def test_strict_desktop_does_not_return_same_window_source_in_disguise(self):
        client = Client(1, (0, 0, 640, 360))
        black = Image.new('RGB', (640, 360), 'black')
        window = Image.new('RGB', (640, 360), '#2a514e')
        with (patch('arena_capture._grab_screen', return_value=black),
              patch('arena_capture._grab_window', return_value=window) as alternate):
            self.assertIsNone(grab_client(client, require_preferred=True))
            alternate.assert_not_called()
            self.assertIs(grab_client(client, window_first=True, require_preferred=True), window)
        alternate.assert_called_once_with(client)
