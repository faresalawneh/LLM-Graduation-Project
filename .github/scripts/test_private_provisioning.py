import tempfile
import unittest
from pathlib import Path

from private_provisioning import SOURCE, render


class PrivateConfig(unittest.TestCase):
    def test_isolated_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "candidate"
            plugin = render("inferscope", output)
            self.assertEqual(plugin, "inferscope-prometheus-datasource")
            for source in SOURCE.rglob("*"):
                if source.is_file():
                    relative = source.relative_to(SOURCE)
                    expected = source.read_bytes()
                    if str(relative) == "datasources/prometheus.yml":
                        self.assertIn(b"type: prometheus\n", expected)
                        expected = expected.replace(b"type: prometheus\n", f"type: {plugin}\n".encode())
                    self.assertEqual((output / relative).read_bytes(), expected)
            with self.assertRaises(FileExistsError):
                render("inferscope", output)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            render("example", SOURCE / "nested")
        with self.assertRaises(ValueError):
            render("bad\nslug", SOURCE)
