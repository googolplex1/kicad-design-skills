"""Behaviour of tools/install_skills.py on temporary skills directories."""
import contextlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("install_skills", ROOT / "tools/install_skills.py")
assert spec is not None and spec.loader is not None
install_skills = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install_skills)


def in_git_checkout() -> bool:
    """Return whether the repository is a git checkout with a commit, which the installer exports from."""
    if shutil.which("git") is None:
        return False
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True).returncode == 0


@unittest.skipUnless(in_git_checkout(), "needs a git checkout of the repository")
class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name) / "skills"

    def run_main(self, *args: str) -> tuple[int, str]:
        """Run the installer quietly and return its exit code and output."""
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = install_skills.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_installs_the_committed_skills_and_drops_stale_files(self) -> None:
        stale = self.target / "kicad-pcb" / "references" / "removed-long-ago.md"
        stale.parent.mkdir(parents=True)
        (self.target / "kicad-pcb" / "SKILL.md").write_text("old", encoding="utf-8")
        stale.write_text("old", encoding="utf-8")
        code, out = self.run_main(str(self.target))
        self.assertEqual(code, 0, out)
        self.assertFalse(stale.exists())
        for name in install_skills.SKILLS:
            committed = subprocess.run(["git", "-C", str(ROOT), "show", f"HEAD:{name}/SKILL.md"],
                                       capture_output=True, check=True).stdout
            installed = (self.target / name / "SKILL.md").read_bytes()
            self.assertEqual(installed.replace(b"\r\n", b"\n"), committed)  # git archive applies core.autocrlf
            self.assertIn(f"{self.target / name}: installed", out)
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), sorted(install_skills.SKILLS))

    def test_refuses_a_folder_that_is_not_an_installed_skill(self) -> None:
        (self.target / "kicad-pcb").mkdir(parents=True)
        (self.target / "kicad-pcb" / "notes.txt").write_text("mine", encoding="utf-8")
        code, out = self.run_main(str(self.target))
        self.assertEqual(code, 1)
        self.assertIn("holds no SKILL.md", out)
        self.assertTrue((self.target / "kicad-pcb" / "notes.txt").exists())
        self.assertFalse((self.target / "kicad-schematic").exists())

    def test_needs_a_target_unless_it_reads_them_from_git_config(self) -> None:
        with self.assertRaises(SystemExit):
            self.run_main()


if __name__ == "__main__":
    unittest.main()
