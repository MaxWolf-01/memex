"""Tests for each `memex` command as a user runs it: what it prints, where, and the exit code."""

import os
import subprocess
import sys
import tomllib
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from memex_md.db import get_connection

from .conftest import Memex

type MakeVault = Callable[..., Path]


@pytest.fixture
def make_vault(memex: Memex, tmp_path: Path) -> MakeVault:
    """Writes the notes to a directory of the vault's name and adds it as a vault."""

    def make(name: str, notes: dict[str, str], model: str = "none") -> Path:
        root = tmp_path / name
        write_notes(root, notes)
        assert memex("vault:add", name, root, "--model", model).code == 0
        return root

    return make


def write_notes(root: Path, notes: dict[str, str]) -> None:
    root.mkdir(exist_ok=True)
    for path, content in notes.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content)


class TestEntryPoint:
    @pytest.mark.parametrize("flag", ["--version", "-V"])
    def test_version(self, memex: Memex, flag: str):
        pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
        ran = memex(flag)
        assert (ran.code, ran.out) == (0, pyproject["project"]["version"] + "\n")

    @pytest.mark.parametrize("module", ["memex_md", "memex_md.cli"])
    def test_runs_as_a_module(self, tmp_path: Path, module: str):
        ran = _run_module(module, "vault:list", home=tmp_path)
        assert ran.stdout == "No vaults configured. Use 'memex vault:add <name> <path>...' to add one.\n"

    def test_data_under_the_old_directory_name_is_kept(self, tmp_path: Path):
        old_index = tmp_path / "data" / "memex-md" / "notes" / "index.db"
        old_index.parent.mkdir(parents=True)
        old_index.write_text("the index")

        _run_module("memex_md", "--version", home=tmp_path)

        assert (tmp_path / "data" / "memex" / "notes" / "index.db").read_text() == "the index"
        assert not (tmp_path / "data" / "memex-md").exists()


def _run_module(module: str, *args: str, home: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data")}
    return subprocess.run(
        [sys.executable, "-m", module, *args], env=env, capture_output=True, text=True, timeout=60, check=True
    )


class TestNoSuchVault:
    @pytest.mark.parametrize("command", [["find", "x"], ["search", "x"], ["index"]])
    def test_without_vaults_says_how_to_add_one(self, memex: Memex, command: list[str]):
        ran = memex(*command)
        assert (ran.code, ran.out) == (1, "")
        assert ran.err == "Error: No vaults configured. Run 'memex vault:add <name> <path>...' first.\n"

    @pytest.mark.parametrize(
        "command",
        [
            ["find", "x", "-v", "wrok"],
            ["search", "x", "-v", "wrok"],
            ["index", "-v", "wrok"],
            ["explore", "x", "wrok"],
            ["rename", "x", "y", "wrok"],
            ["vault:info", "wrok"],
        ],
    )
    def test_unknown_vault_names_the_ones_there_are(self, memex: Memex, make_vault: MakeVault, command: list[str]):
        make_vault("work", {})
        ran = memex(*command)
        assert (ran.code, ran.out) == (1, "")
        assert ran.err == "Error: Unknown vault 'wrok'. Available: ['work']\n"


class TestFind:
    def test_one_vault_prints_bare_paths(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {"docs/auth.md": "", "zebra.md": ""})
        ran = memex("find", "auth")
        assert (ran.code, ran.out) == (0, "docs/auth.md\n")

    def test_matches_in_several_vaults_are_grouped_by_vault(self, memex: Memex, make_vault: MakeVault):
        make_vault("home", {"auth.md": ""})
        make_vault("work", {"docs/auth.md": ""})
        assert memex("find", "auth").out == "home\n  auth.md\nwork\n  docs/auth.md\n"

    def test_a_path_two_vaults_share_is_listed_under_each(self, memex: Memex, make_vault: MakeVault):
        make_vault("home", {"auth.md": ""})
        make_vault("work", {"auth.md": ""})
        assert memex("find", "auth").out == "home\n  auth.md\nwork\n  auth.md\n"

    def test_the_limit_keeps_the_best_matches_of_all_vaults(self, memex: Memex, make_vault: MakeVault):
        make_vault("home", {"authors.md": "", "auth-flow.md": ""})
        make_vault("work", {"auth.md": ""})
        assert memex("find", "auth", "-n", 1).out == "auth.md\n"

    def test_no_match(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {"auth.md": ""})
        assert memex("find", "zzzzxyzzy").out == "No matches for 'zzzzxyzzy'\n"


@pytest.mark.usefixtures("sentence_transformers")
class TestSearch:
    NOTES = {
        "deploy.md": "---\ntags: [ops, ci]\naliases: [release, ship]\n---\nserver rollout",
        "recipes/soup.md": "carrot onion",
        "recipes/stew.md": "carrot onion beef potato",
    }

    def test_prints_paths_nearest_first(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", self.NOTES, model="some/model")
        ran = memex("search", "carrot onion")
        assert (ran.code, ran.out) == (0, "work\n  recipes/soup.md\n  recipes/stew.md\n  deploy.md\n")
        assert ran.err == "Embedding 3 notes...\n"

    def test_pages_follow_on_from_each_other(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", self.NOTES, model="some/model")
        assert memex("search", "carrot onion", "-n", 2, "-p", 2).out == "work\n  deploy.md\n"
        assert memex("search", "carrot onion", "-n", 2, "-p", 3).out == "No results for 'carrot onion'\n"

    def test_full_prints_each_note_with_its_metadata(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", self.NOTES, model="some/model")
        assert memex("search", "server rollout", "--full", "-n", 1).out == (
            "work\n\n--- deploy.md [work] ---\ntags: #ops #ci\naliases: release, ship\n\n"
            + self.NOTES["deploy.md"]
            + "\n"
        )
        assert memex("search", "carrot onion", "--full", "-n", 1).out == (
            "work\n\n--- recipes/soup.md [work] ---\n\ncarrot onion\n"
        )

    def test_vault_without_a_model_is_named_as_skipped(self, memex: Memex, make_vault: MakeVault):
        make_vault("plain", {"soup.md": "carrot"})
        make_vault("work", {"soup.md": "carrot"}, model="some/model")
        assert memex("search", "carrot").out == ("plain: semantic search disabled (model=none)\nwork\n  soup.md\n")

    def test_a_long_first_embedding_reports_its_progress(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {f"n{i}.md": "" for i in range(129)}, model="some/model")
        assert memex("index").err == "Embedding 129 notes...\n  128/129 embedded\n"

    def test_only_a_changed_note_is_embedded_again(self, memex: Memex, make_vault: MakeVault):
        root = make_vault("work", self.NOTES, model="some/model")
        memex("index")
        assert memex("index").err == ""

        soup = root / "recipes" / "soup.md"
        soup.write_text("lentil")
        os.utime(soup, (soup.stat().st_atime, soup.stat().st_mtime + 10))

        ran = memex("search", "lentil", "-n", 1)
        assert (ran.out, ran.err) == ("work\n  recipes/soup.md\n", "Embedding 1 notes...\n")

    def test_a_deleted_note_takes_no_place(self, memex: Memex, make_vault: MakeVault):
        root = make_vault("work", self.NOTES, model="some/model")
        assert memex("search", "carrot onion", "-n", 1).out == "work\n  recipes/soup.md\n"
        (root / "recipes" / "soup.md").unlink()
        assert memex("search", "carrot onion", "-n", 1).out == "work\n  recipes/stew.md\n"

    def test_a_renamed_note_takes_one_place(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", self.NOTES, model="some/model")
        memex("index")
        memex("rename", "soup", "broth", "work")
        assert memex("search", "carrot onion", "-n", 2).out == "work\n  recipes/broth.md\n  recipes/stew.md\n"

    def test_an_index_that_kept_the_embedding_of_a_deleted_note_is_cleared_of_it(
        self, memex: Memex, make_vault: MakeVault
    ):
        root = make_vault("work", self.NOTES, model="some/model")
        memex("index")
        (root / "recipes" / "stew.md").unlink()
        with closing(get_connection(memex.data / "work" / "index.db")) as conn, conn:
            conn.execute("DELETE FROM notes WHERE path = 'recipes/stew.md'")

        # SQLite gives the next note the row number, and so the old embedding, of the last one deleted.
        (root / "zebra.md").write_text("stripes")
        assert memex("explore", "zebra", "work").out == "zebra.md [work]\n"

        ran = memex("search", "carrot onion beef potato", "-n", 1)
        assert (ran.out, ran.err) == ("work\n  recipes/soup.md\n", "Embedding 1 notes...\n")


@pytest.mark.usefixtures("no_sentence_transformers")
def test_search_without_the_semantic_extra_says_what_to_install(memex: Memex, make_vault: MakeVault):
    make_vault("work", {"auth.md": ""}, model="some/model")
    ran = memex("search", "auth")
    assert (ran.code, ran.out) == (1, "")
    assert ran.err == (
        "Error: sentence-transformers is required for semantic search. Install with: pip install memex-md[semantic]\n"
    )


class TestExplore:
    def test_links_are_grouped_by_directory(self, memex: Memex, make_vault: MakeVault):
        make_vault(
            "work",
            {
                "hub.md": "[[zeta]] [[alpha]] [[top]] [[twin]] [[nowhere]] [[absent]]",
                "docs/zeta.md": "[[hub]]",
                "docs/alpha.md": "",
                "top.md": "[[hub]]",
                "a/twin.md": "",
                "b/twin.md": "",
            },
        )
        assert memex("explore", "hub", "work").out == (
            "hub.md [work]\n"
            "\n"
            "Outlinks:\n"
            "  top.md\n"
            "  a/\n"
            "    twin.md\n"
            "  b/\n"
            "    twin.md\n"
            "  docs/\n"
            "    alpha.md\n"
            "    zeta.md\n"
            "  (unresolved)\n"
            "    absent\n"
            "    nowhere\n"
            "\n"
            "Backlinks:\n"
            "  top.md\n"
            "  docs/\n"
            "    zeta.md\n"
        )
        assert memex("explore", "top", "work").out == "top.md [work]\n\nOutlinks:\n  hub.md\n\nBacklinks:\n  hub.md\n"

    def test_full_prints_the_note_with_its_metadata(self, memex: Memex, make_vault: MakeVault):
        tagged = "---\ntags: [ops, ci]\naliases: [release, ship]\n---\nrollout"
        make_vault("work", {"deploy.md": tagged, "bare.md": "nothing else"})
        assert memex("explore", "deploy", "work", "--full").out == (
            f"--- deploy.md [work] ---\ntags: #ops #ci\naliases: release, ship\n\n{tagged}\n"
        )
        assert memex("explore", "bare", "work", "--full").out == "--- bare.md [work] ---\n\nnothing else\n"

    def test_a_path_in_another_case_finds_the_one_note_it_can_mean(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {"docs/Guide.md": ""})
        assert memex("explore", "Docs/guide", "work").out == "docs/Guide.md [work]\n"

    def test_a_path_that_matches_nothing(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {"docs/guide.md": ""})
        ran = memex("explore", "docs/other", "work")
        assert (ran.code, ran.out, ran.err) == (1, "", "Error: Note not found: docs/other\n")

    @pytest.mark.usefixtures("sentence_transformers")
    def test_similar_notes_come_with_their_distance_and_leave_out_linking_notes(
        self, memex: Memex, make_vault: MakeVault
    ):
        make_vault(
            "work",
            {
                "a.md": "red blue",
                "b.md": "red blue",  # two of three words shared: 1 - 2/3
                "c.md": "red green",  # one of three words shared: 1 - 1/3
                "linking.md": "red blue [[a]]",
            },
            model="some/model",
        )
        memex("index")
        assert memex("explore", "a", "work").out == (
            "a.md [work]\n\nBacklinks:\n  linking.md\n\nSimilar:\n  b.md  (0.333)\n  c.md  (0.667)\n"
        )

    @pytest.mark.usefixtures("sentence_transformers")
    def test_the_five_nearest_are_shown(self, memex: Memex, make_vault: MakeVault):
        # Each further note shares one word fewer of the six.
        words = ["one", "two", "three", "four", "five", "six"]
        notes = {f"n{i}.md": " ".join(words[i:] + [f"other{i}x{j}" for j in range(i)]) for i in range(6)}
        make_vault("work", {"start.md": " ".join(words), **notes}, model="some/model")
        memex("index")
        similar = memex("explore", "start", "work").out.split("Similar:\n")[1]
        assert [line.split()[0] for line in similar.splitlines()] == ["n0.md", "n1.md", "n2.md", "n3.md", "n4.md"]

    @pytest.mark.usefixtures("sentence_transformers")
    def test_a_vault_never_indexed_for_search_has_no_similar_notes(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {"a.md": "red blue [[b]]", "b.md": "red blue"}, model="some/model")
        ran = memex("explore", "a", "work")
        assert (ran.code, ran.out) == (0, "a.md [work]\n\nOutlinks:\n  b.md\n")

    @pytest.mark.usefixtures("sentence_transformers")
    def test_a_note_not_embedded_yet_has_no_similar_notes(self, memex: Memex, make_vault: MakeVault):
        root = make_vault("work", {"old.md": "red blue"}, model="some/model")
        memex("index")
        (root / "new.md").write_text("red blue")
        assert memex("explore", "new", "work").out == "new.md [work]\n"


class TestRead:
    @pytest.fixture(autouse=True)
    def _obsidian_cli_available(self):
        with patch("memex_md.cli.shutil.which", return_value="/usr/bin/obsidian-cli"):
            yield

    @pytest.mark.parametrize(("stdout", "printed"), [('=> "the note"\n', "the note\n"), ('=> ""\n', "")])
    def test_prints_the_note(self, memex: Memex, stdout: str, printed: str):
        answer = subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")
        with patch("memex_md.cli.subprocess.run", return_value=answer):
            ran = memex("read", "some note")
        assert (ran.code, ran.out) == (0, printed)


class TestRename:
    def test_lists_the_files_it_updated(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {"docs/old.md": "", "a.md": "[[old]]", "b.md": "[[docs/old]]", "c.md": "[[a]]"})
        ran = memex("rename", "old", "new", "work")
        assert ran.code == 0
        lines = ran.out.splitlines()
        assert lines[:2] == ["Renamed: docs/old.md -> docs/new.md", "Updated 2 file(s):"]
        assert sorted(lines[2:]) == ["  a.md", "  b.md"]

    def test_no_links(self, memex: Memex, make_vault: MakeVault):
        make_vault("work", {"old.md": ""})
        assert memex("rename", "old", "new.md", "work").out == "Renamed: old.md -> new.md\nNo links to update.\n"

    def test_a_title_link_goes_with_the_first_note_of_that_title(self, memex: Memex, make_vault: MakeVault):
        notes = {"a/config.md": "", "b/config.md": "", "index.md": "[[config]]"}
        root = make_vault("work", notes)
        assert memex("rename", "b/config", "settings", "work").out == (
            "Renamed: b/config.md -> b/settings.md\n"
            "No links to update.\n"
            "Warning: Skipped 1 ambiguous link(s). These are title-based links where multiple files share the same title. "
            "Update them manually or use path-based links.\n"
            "  index.md [[config]]\n"
        )
        write_notes(root, {"b/config.md": ""})
        assert memex("rename", "a/config", "options", "work").out == (
            "Renamed: a/config.md -> a/options.md\nUpdated 1 file(s):\n  index.md\n"
        )
        assert (root / "index.md").read_text() == "[[options]]"

    def test_a_path_link_goes_with_the_lowercase_one_of_two_case_variants(self, memex: Memex, make_vault: MakeVault):
        root = make_vault("work", {"docs/guide.md": "", "docs/Guide.md": "", "index.md": "[[docs/guide]]"})
        if len(list((root / "docs").iterdir())) == 1:
            pytest.skip("Filesystem is case-insensitive")
        skipped = memex("rename", "docs/Guide.md", "handbook", "work").out.splitlines()
        assert skipped[1] == "No links to update."
        assert skipped[-1] == "  index.md [[docs/guide]]"

        write_notes(root, {"docs/Guide.md": ""})
        memex("rename", "docs/guide.md", "manual", "work")
        assert (root / "index.md").read_text() == "[[docs/manual]]"

    def test_a_link_that_already_reads_the_new_name_is_no_update(self, memex: Memex, make_vault: MakeVault):
        root = make_vault("work", {"note.md": "", "index.md": "[[Note]]"})
        if (root / "Note.md").exists():
            pytest.skip("Filesystem is case-insensitive")
        assert memex("rename", "note", "Note", "work").out == "Renamed: note.md -> Note.md\nNo links to update.\n"

    def test_a_notes_links_to_itself_are_updated(self, memex: Memex, make_vault: MakeVault):
        root = make_vault("work", {"docs/old.md": "[[old#Usage]] [[docs/old|here]] [[other]]"})
        assert memex("rename", "old", "new", "work").out == (
            "Renamed: docs/old.md -> docs/new.md\nUpdated 1 file(s):\n  docs/new.md\n"
        )
        assert (root / "docs" / "new.md").read_text() == "[[new#Usage]] [[docs/new|here]] [[other]]"

    def test_a_note_at_the_same_path_in_another_directory_of_the_vault_is_updated_too(
        self, memex: Memex, make_vault: MakeVault, tmp_path: Path
    ):
        work, more = make_vault("work", {"docs/old.md": "one [[old]]"}), tmp_path / "more"
        write_notes(more, {"docs/old.md": "two [[old]]"})
        memex("vault:add", "work", more)
        assert memex("rename", "docs/old.md", "new", "work").out == (
            "Renamed: docs/old.md -> docs/new.md\nUpdated 2 file(s):\n  docs/old.md\n  docs/new.md\n"
        )
        texts = [(root / "docs" / name).read_text() for root, name in ((work, "new.md"), (more, "old.md"))]
        assert texts == ["one [[new]]", "two [[new]]"]

    @pytest.mark.parametrize("linking", ["work", "more"])
    def test_a_link_is_found_whichever_directory_shares_the_path_of_its_note(
        self, memex: Memex, make_vault: MakeVault, tmp_path: Path, linking: str
    ):
        work, more = make_vault("work", {"old.md": "", "index.md": "no link"}), tmp_path / "more"
        write_notes(more, {"index.md": "no link"})
        write_notes(tmp_path / linking, {"index.md": "[[old]]"})
        memex("vault:add", "work", more)
        assert (
            memex("rename", "old", "new", "work").out == "Renamed: old.md -> new.md\nUpdated 1 file(s):\n  index.md\n"
        )
        texts = {root.name: (root / "index.md").read_text() for root in (work, more)}
        assert texts == {"work": "no link", "more": "no link", linking: "[[new]]"}

    def test_linking_notes_of_one_path_are_each_updated(self, memex: Memex, make_vault: MakeVault, tmp_path: Path):
        work, more = make_vault("work", {"old.md": "", "index.md": "[[old]]"}), tmp_path / "more"
        write_notes(more, {"index.md": "see [[old]]"})
        memex("vault:add", "work", more)
        assert memex("rename", "old", "new", "work").out == (
            "Renamed: old.md -> new.md\nUpdated 2 file(s):\n  index.md\n  index.md\n"
        )
        assert [(root / "index.md").read_text() for root in (work, more)] == ["[[new]]", "see [[new]]"]

    def test_a_linking_note_in_a_directory_that_is_away_is_passed_over(
        self, memex: Memex, make_vault: MakeVault, tmp_path: Path
    ):
        make_vault("work", {"old.md": ""})
        disk = tmp_path / "disk"
        write_notes(disk, {"d.md": "[[old]]"})
        memex("vault:add", "work", disk)
        memex("index")
        disk.rename(tmp_path / "unmounted")
        assert memex("rename", "old", "new", "work").out == "Renamed: old.md -> new.md\nNo links to update.\n"

    def test_a_skipped_link_of_the_renamed_note_is_listed_under_its_new_path(
        self, memex: Memex, make_vault: MakeVault, tmp_path: Path
    ):
        make_vault("work", {"a/config.md": "", "b/config.md": "[[config]]"})
        more = tmp_path / "more"
        write_notes(more, {"b/index.md": "[[config]]"})
        memex("vault:add", "work", more)
        skipped = memex("rename", "b/config", "settings", "work").out.splitlines()[3:]
        assert sorted(skipped) == ["  b/index.md [[config]]", "  b/settings.md [[config]]"]

    def test_links_are_updated_in_every_directory_of_the_vault_and_none_taken_out_of_it(
        self, memex: Memex, make_vault: MakeVault, tmp_path: Path
    ):
        make_vault("work", {"old.md": ""})
        kept, removed = tmp_path / "kept", tmp_path / "removed"
        write_notes(kept, {"k.md": "[[old]]"})
        write_notes(removed, {"r.md": "[[old]]"})
        memex("vault:add", "work", removed, kept)
        memex("index")
        memex("vault:remove", "work", "--path", removed)

        assert memex("rename", "old", "new", "work").out == "Renamed: old.md -> new.md\nUpdated 1 file(s):\n  k.md\n"
        assert (kept / "k.md").read_text() == "[[new]]"
        assert (removed / "r.md").read_text() == "[[old]]"


def test_index_counts_notes_and_paths_of_each_vault(memex: Memex, make_vault: MakeVault, tmp_path: Path):
    make_vault("home", {"a.md": ""})
    make_vault("work", {"a.md": "", "b.md": ""})
    more = tmp_path / "more"
    write_notes(more, {"c.md": ""})
    memex("vault:add", "work", more)
    assert memex("index").out == "home: 1 notes, 1 path(s)\nwork: 3 notes, 2 path(s)\n"
    assert memex("index", "-v", "home").out == "home: 1 notes, 1 path(s)\n"


class TestVaults:
    @pytest.fixture
    def dirs(self, tmp_path: Path) -> tuple[Path, Path]:
        notes, journal = tmp_path / "notes", tmp_path / "journal"
        write_notes(notes, {"a.md": "", "b.md": "", "skip.gen.md": ""})
        write_notes(journal, {"day.md": ""})
        return notes, journal

    def test_add_creates_then_extends(self, memex: Memex, dirs: tuple[Path, Path]):
        notes, journal = dirs
        assert memex("vault:add", "me", notes).out == (
            f"Vault 'me': 1 path(s), model=google/embeddinggemma-300m\n  {notes}\n"
        )
        assert memex("vault:add", "me", notes, journal, "--model", "none").out == (
            f"Vault 'me': 2 path(s), model=none\n  {notes}\n  {journal}\n"
        )

    @pytest.mark.parametrize("when", ["created", "extended"])
    def test_add_with_ignore_keeps_matching_files_out(self, memex: Memex, dirs: tuple[Path, Path], when: str):
        notes, _ = dirs
        if when == "extended":
            memex("vault:add", "me", notes, "--model", "none")
        memex("vault:add", "me", notes, "--model", "none", "--ignore", "*.gen.md")
        assert memex("index").out == "me: 2 notes, 1 path(s)\n"

    def test_add_refuses_what_is_no_directory(self, memex: Memex, dirs: tuple[Path, Path], tmp_path: Path):
        ran = memex("vault:add", "me", dirs[0], tmp_path / "typo")
        assert (ran.code, ran.out, ran.err) == (1, "", f"Error: Not a directory: {tmp_path / 'typo'}\n")
        assert not memex.config.exists()

    def test_list_names_a_model_only_where_it_is_not_the_default(self, memex: Memex, dirs: tuple[Path, Path]):
        notes, journal = dirs
        memex("vault:add", "work", journal, "--model", "some/model")
        memex("vault:add", "me", notes)
        assert memex("vault:list").out == f"me\n  {notes}\nwork (model: some/model)\n  {journal}\n"

    def test_info_counts_notes_per_path(self, memex: Memex, dirs: tuple[Path, Path]):
        notes, journal = dirs
        memex("vault:add", "me", notes, journal, "--model", "none")
        counts = f"  paths:\n    {notes} — 3 notes\n    {journal} — 1 notes\n  total: 4 notes\n"
        assert memex("vault:info", "me").out == "me\n  model: none\n  db: not yet created\n" + counts
        db = memex.data / "me" / "index.db"
        assert memex("vault:info", "me").out == f"me\n  model: none\n  db: {db} (0.0 MB)\n" + counts

    def test_remove_a_path_then_the_last_one(self, memex: Memex, dirs: tuple[Path, Path]):
        notes, journal = dirs
        memex("vault:add", "me", notes, journal)
        assert memex("vault:remove", "me", "--path", journal).out == f"Removed {journal} from vault 'me'\n"
        assert memex("vault:list").out == f"me\n  {notes}\n"
        assert memex("vault:remove", "me", "--path", notes).out == "Removed vault 'me' (last path removed)\n"
        assert memex("vault:list").out.startswith("No vaults configured.")

    def test_find_lists_no_notes_of_a_removed_path(self, memex: Memex, dirs: tuple[Path, Path]):
        notes, journal = dirs
        memex("vault:add", "me", notes, journal, "--model", "none")
        assert memex("find", "day").out == "day.md\na.md\n"
        memex("vault:remove", "me", "--path", journal)
        assert memex("find", "day").out == "a.md\n"

    @pytest.mark.usefixtures("sentence_transformers")
    def test_notes_of_a_removed_path_take_no_place_in_search(self, memex: Memex, dirs: tuple[Path, Path]):
        notes, journal = dirs
        write_notes(notes, {"soup.md": "carrot onion"})
        write_notes(journal, {"day.md": "carrot"})
        memex("vault:add", "me", notes, journal, "--model", "some/model")
        assert memex("search", "carrot", "-n", 1).out == "me\n  day.md\n"
        memex("vault:remove", "me", "--path", journal)
        assert memex("search", "carrot", "-n", 1).out == "me\n  soup.md\n"

    def test_remove_a_whole_vault(self, memex: Memex, dirs: tuple[Path, Path]):
        memex("vault:add", "me", *dirs)
        assert memex("vault:remove", "me").out == "Removed vault 'me'\n"
        assert memex("vault:list").out.startswith("No vaults configured.")

    def test_remove_an_unknown_vault(self, memex: Memex):
        ran = memex("vault:remove", "me")
        assert (ran.code, ran.out, ran.err) == (1, "", "Error: Unknown vault 'me'\n")


class TestLogs:
    def test_prints_the_last_lines(self, memex: Memex):
        memex.log.parent.mkdir()
        memex.log.write_text("".join(f"entry {i}\n" for i in range(30)))
        assert memex("logs").out.splitlines() == [f"entry {i}" for i in range(10, 30)]
        assert memex("logs", "-n", 2).out == "entry 28\nentry 29\n"

    def test_shows_what_earlier_commands_logged(self, tmp_path: Path):
        write_notes(tmp_path / "work", {"auth.md": ""})
        for command in (["vault:add", "work", str(tmp_path / "work"), "--model", "none"], ["find", "auth"]):
            _run_module("memex_md", *command, home=tmp_path)
        assert (
            'find(query="auth", vault=None, limit=10) -> 1 results'
            in _run_module("memex_md", "logs", home=tmp_path).stdout
        )

    def test_no_log_yet(self, memex: Memex):
        ran = memex("logs")
        assert (ran.code, ran.out, ran.err) == (0, "", "No log file yet.\n")


class TestConfig:
    def test_prints_the_file_as_it_is(self, memex: Memex):
        memex.config.parent.mkdir()
        memex.config.write_text('# mine\n[defaults]\nmodel = "none"')
        assert memex("config").out == '# mine\n[defaults]\nmodel = "none"'

    def test_no_file_yet(self, memex: Memex):
        ran = memex("config")
        assert (ran.code, ran.out) == (0, "")
        assert ran.err == "No config file yet. Use 'memex vault:add <name> <path>...' to create one.\n"
