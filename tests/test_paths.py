import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from listening.paths import flake_ref, get_data_dir, get_songs_dir, get_venv_dir, open_folder_in_file_manager


class PathsTests(unittest.TestCase):
    def test_data_and_songs_dir_never_use_writable_repo_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "repo"
            repo_root.mkdir()
            with mock.patch.dict(os.environ, {}, clear=True):
                data_dir = get_data_dir(repo_root)
                songs_dir = get_songs_dir(repo_root)
                self.assertEqual(data_dir, Path.home() / ".local" / "share" / "listening")
                self.assertEqual(songs_dir, Path.home() / ".local" / "share" / "listening" / "songs")

    def test_xdg_and_env_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "repo"
            xdg_dir = Path(tmp) / "xdg_data"
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg_dir)}, clear=True):
                self.assertEqual(get_data_dir(repo_root), xdg_dir / "listening")
                self.assertEqual(get_songs_dir(repo_root), xdg_dir / "listening" / "songs")

            custom_songs = Path(tmp) / "my_songs"
            with mock.patch.dict(os.environ, {"LISTENING_SONGS_DIR": str(custom_songs)}, clear=True):
                self.assertEqual(get_songs_dir(repo_root), custom_songs)

    def test_get_venv_dir_prefers_data_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "repo"
            data_dir = Path(tmp) / "data"
            venv_py = data_dir / "venv" / "bin" / "python"
            venv_py.parent.mkdir(parents=True)
            venv_py.write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"LISTENING_DATA_DIR": str(data_dir)}, clear=True):
                self.assertEqual(get_venv_dir(repo_root), data_dir / "venv")

    def test_open_folder_in_file_manager_uses_luciole(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "songs" / "demo"
            with mock.patch("listening.paths.shutil.which", side_effect=lambda name: "/usr/bin/luciole" if name == "luciole" else None), \
                 mock.patch("listening.paths.subprocess.Popen") as popen_mock:
                ok, opener, folder = open_folder_in_file_manager(target)
                self.assertTrue(ok)
                self.assertEqual(opener, "luciole")
                self.assertEqual(folder, "demo")
                self.assertTrue(target.is_dir())
                popen_mock.assert_called_once()
                self.assertEqual(popen_mock.call_args[0][0], ["/usr/bin/luciole", str(target)])

    def test_flake_ref_handles_nix_store_subpath(self):
        store_dir = Path("/nix/store/abc123-listening-0.2.0/share/listening")
        self.assertEqual(
            flake_ref(store_dir),
            "path:/nix/store/abc123-listening-0.2.0?dir=share/listening",
        )
        repo_dir = Path("/home/fung/projects/listening")
        self.assertEqual(flake_ref(repo_dir), "path:/home/fung/projects/listening")


if __name__ == "__main__":
    unittest.main()
