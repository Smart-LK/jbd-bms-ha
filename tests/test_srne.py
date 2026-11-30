import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "srne_modbus"))
from srne import change_limit, command_value


class SrneTests(unittest.TestCase):
    def test_validation(self):
        self.assertEqual(command_value(b"25.0", 30), 25)
        for value in (b"0", b"24", b"35", b"nan", b"25.1", b"25e0", b"-5"):
            with self.assertRaises(ValueError):
                command_value(value, 30)

    def test_only_allowed_register_and_readback(self):
        port = Mock()
        port.read_register.side_effect = [20, 25]
        self.assertEqual(change_limit(port, 25, 30), 25)
        port.write_register.assert_called_once_with(0xE20A, 25, 1, functioncode=6)
        self.assertEqual(port.read_register.call_count, 2)

    def test_no_unnecessary_write_and_no_false_confirmation(self):
        port = Mock()
        port.read_register.return_value = 25
        self.assertEqual(change_limit(port, 25, 30), 25)
        port.write_register.assert_not_called()
        with self.assertRaises(ValueError):
            change_limit(port, 30, 30)
        self.assertEqual(port.write_register.call_count, 1)
        with self.assertRaises(ValueError):
            change_limit(port, 35, 30)
        self.assertEqual(port.write_register.call_count, 1)
