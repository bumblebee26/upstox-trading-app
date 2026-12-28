"""The public skill in skills/ points at this repo's files and carries nothing of the owner's."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "paper-trading-platform"
REPO = "https://github.com/bumblebee26/upstox-trading-app/blob/main/"
PRIVATE = {"an AWS account number": r"\b\d{12}\b", "an email address": r"[\w.+-]+@[\w-]+\.\w+",
           "an app, bucket or Databricks address": r"lambda-url|amazonaws\.com|cloud\.databricks\.com|dapi[0-9a-f]{8}",
           "an access key": r"AKIA[0-9A-Z]{8}|gh[pos]_\w{10}|github_pat_|sk-ant-"}


class PublicSkill(unittest.TestCase):
    def setUp(self):
        self.pages = {p: p.read_text(encoding="utf-8") for p in SKILL.rglob("*.md")}

    def test_every_link_leads_somewhere(self):
        for page, text in self.pages.items():
            for link in re.findall(r"\]\(([^)#]+)", text):
                with self.subTest(page=page.name, link=link):
                    if link.startswith(REPO):
                        self.assertTrue((ROOT / link[len(REPO):]).is_file())
                    elif not link.startswith("https://"):
                        self.assertTrue((page.parent / link).is_file())

    def test_every_guide_is_named_in_the_main_file(self):
        main = self.pages[SKILL / "SKILL.md"]
        for page in (SKILL / "references").glob("*.md"):
            self.assertIn(f"references/{page.name}", main)

    def test_nothing_private(self):
        for page, text in self.pages.items():
            for what, pattern in PRIVATE.items():
                self.assertIsNone(re.search(pattern, text), f"{page.name} holds {what}")

    def test_the_listing_points_at_the_skill(self):
        plugin, = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["plugins"]
        folder, = plugin["skills"]
        self.assertTrue((ROOT / plugin["source"] / folder / "SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
