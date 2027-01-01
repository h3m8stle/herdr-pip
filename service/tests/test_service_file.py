import os
import unittest
from unittest import mock

from herdr_pip_service.__main__ import service_file, service_file_text


class ServiceFile(unittest.TestCase):
    def test_path(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/data"}):
            self.assertEqual(
                str(service_file()), "/data/dbus-1/services/io.github.hungify.HerdrPipService.service"
            )

    def test_python_path_is_quoted(self) -> None:
        self.assertIn("\nExec='/a b/python' -P -m herdr_pip_service run\n", service_file_text("/a b/python"))
