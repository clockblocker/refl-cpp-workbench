from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb
from workbench.pr_audit import (
    audit_description_text,
    audit_diff_static,
    audit_git_pr,
    extract_compilable_cpp_snippets,
)
from workbench.qualify import (
    _classify_compiler,
    _header_required_format,
    discover_installed_formats,
    merge_qualify_receipts,
    render_qualify_markdown,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


class TestPrAuditDescription(unittest.TestCase):
    def test_fake_test_claim_on_prod_only_diff(self) -> None:
        desc = (
            "## Problem\nFixes bug and adds unit tests in `tests/json/test_foo.cpp`.\n"
        )
        findings = audit_description_text(
            desc, pr_label="#999", diff_files=["include/rfl/AllOf.hpp"]
        )
        codes = {f.code for f in findings}
        self.assertIn("FAKE_TEST_CLAIM", codes)

        # Clean when diff actually touches tests/
        findings_ok = audit_description_text(
            desc, pr_label="#999", diff_files=["include/rfl/AllOf.hpp", "tests/json/test_foo.cpp"]
        )
        self.assertNotIn("FAKE_TEST_CLAIM", {f.code for f in findings_ok})

    def test_fork_leaks_vs_valid_upstream_links(self) -> None:
        bad = (
            "See clockblocker/reflect-cpp#408, refl-cpp-workbench#33, queue-tests/json/x.cpp, "
            "and bare #62.\n"
        )
        findings = audit_description_text(bad, pr_label="#322")
        leaks = [f for f in findings if f.code == "FORK_LEAK"]
        self.assertGreaterEqual(len(leaks), 4)

        good = (
            "Follow-up to [PR #808](https://github.com/munich-data-engineering/reflect-cpp/pull/808) "
            "and [issue #801][i801]. Uses `#include <rfl.hpp>`.\n\n"
            "[i801]: https://github.com/munich-data-engineering/reflect-cpp/issues/801\n"
        )
        findings_good = audit_description_text(good, pr_label="#408")
        self.assertNotIn("FORK_LEAK", {f.code for f in findings_good})

    def test_comment_only_snippet_prose_vs_diagram(self) -> None:
        prose_fake = "## Problem\n```cpp\n// Before: slow\n// After: fast\n```\n"
        f_err = audit_description_text(prose_fake, pr_label="#1")
        cmts = [f for f in f_err if f.code == "COMMENT_ONLY_SNIPPET"]
        self.assertEqual(len(cmts), 1)
        self.assertEqual(cmts[0].severity, "error")

        diagram = (
            "## Problem\n```cpp\n"
            "// validate_impl<T, C1, C2>\n"
            "//   -> validate_impl<T, C2>\n"
            "```\n"
        )
        f_warn = audit_description_text(diagram, pr_label="#408")
        cmts_d = [f for f in f_warn if f.code == "COMMENT_ONLY_SNIPPET"]
        self.assertEqual(len(cmts_d), 1)
        self.assertEqual(cmts_d[0].severity, "warning")

    def test_type_name_t_call_typo_and_stale_path_ref(self) -> None:
        desc = (
            "Calls `rfl::type_name_t<Foo>()` and edits `include/rfl/capnproto/Parser.hpp`.\n"
        )
        findings = audit_description_text(
            desc,
            pr_label="#236",
            known_repo_files={"include/rfl/capnproto/NumericListParser.hpp"},
        )
        codes = {f.code for f in findings}
        self.assertIn("TYPE_ALIAS_CALLED_AS_FUNC", codes)
        self.assertIn("STALE_PATH_REF", codes)

        # Valid StringLiteral temporary `.str()` and external consumer links must NOT false-hit.
        valid_desc = (
            "Calls `rfl::type_name_t<Foo>().str()`.\n"
            "| `openmoq/moqx` | Existing | [`tests/protocol/schema_gen.cpp`](https://github.com/openmoq/moqx/blob/abc/tests/protocol/schema_gen.cpp) |\n"
            "| `slang` | Existing | [`include/Config.h`](https://github.com/hudson-trading/slang-server/blob/abc/include/Config.h) |\n"
        )
        valid_findings = audit_description_text(
            valid_desc,
            pr_label="#236",
            diff_files=["include/rfl/AllOf.hpp"],
            known_repo_files={"include/rfl/AllOf.hpp"},
        )
        self.assertEqual(valid_findings, [])

    def test_unverified_benchmark_warning_respects_details(self) -> None:
        raw = "This change is 3.4x faster and 45% smaller.\n"
        self.assertIn("UNVERIFIED_BENCHMARK", {f.code for f in audit_description_text(raw, pr_label="#1")})

        with_details = (
            "Plain summary.\n<details><summary>For Agents</summary>\n3.4x faster\n</details>\n"
        )
        self.assertNotIn(
            "UNVERIFIED_BENCHMARK", {f.code for f in audit_description_text(with_details, pr_label="#1")}
        )


class TestPrAuditDiffStatic(unittest.TestCase):
    def test_prod_only_test_file_policy(self) -> None:
        findings = audit_diff_static(
            "",
            [("A", "tests/json/test_new_case.cpp"), ("M", "tests/json/test_existing.cpp")],
            pr_label="#294",
        )
        by_code = {f.code: f for f in findings}
        self.assertEqual(by_code["NEW_TEST_FILE"].severity, "error")
        self.assertEqual(by_code["MODIFIED_TEST_FILE"].severity, "warning")

    def test_nominmax_and_placement_new_hazards(self) -> None:
        bad_diff = "\n".join(
            [
                "+++ b/include/rfl/Variant.hpp",
                "@@ -10,0 +11,6 @@",
                "+auto hi = std::numeric_limits<int>::max();",
                "+auto lo = std::min(a, b);",
                "+new (data_.data()) T(val);",
                "+// std::min(a, b) in comment is fine",
                '+const char* msg = "std::max(1, 2)";',
                "+auto safe_hi = (std::numeric_limits<int>::max)();",
                "+auto safe_lo = (std::min)(a, b);",
                "+::new (static_cast<void*>(data_.data())) T(val);",
            ]
        )
        findings = audit_diff_static(bad_diff, [("M", "include/rfl/Variant.hpp")], pr_label="#338")
        codes = [f.code for f in findings]
        self.assertEqual(codes.count("NOMINMAX_HAZARD"), 2)
        self.assertEqual(codes.count("UNQUALIFIED_PLACEMENT_NEW"), 1)

    def test_cuda_public_attr_and_install_interface_thirdparty(self) -> None:
        cmake_full = "\n".join(
            [
                "target_compile_definitions(reflectcpp",
                "  PUBLIC",
                '    "yyjson_api=__attribute__((visibility(\\"hidden\\")))"',
                ")",
                "target_include_directories(reflectcpp PUBLIC $<INSTALL_INTERFACE:include/rfl/thirdparty>)",
            ]
        )
        diff_txt = "\n".join(
            [
                "+++ b/CMakeLists.txt",
                "@@ -1,0 +1,5 @@",
                *[f"+{ln}" for ln in cmake_full.splitlines()],
            ]
        )
        findings = audit_diff_static(
            diff_txt,
            [("M", "CMakeLists.txt")],
            pr_label="#258",
            read_head_file=lambda p: cmake_full if p == "CMakeLists.txt" else None,
        )
        codes = {f.code for f in findings}
        self.assertIn("CUDA_HOSTILE_PUBLIC_DEF", codes)
        self.assertIn("INSTALL_INTERFACE_THIRDPARTY", codes)

    def test_processors_doc_heading_placement(self) -> None:
        doc_bad = (
            "## Supported processors\n\n### SnakeCaseToCamelCase\n\n"
            "## Combining several processors\n\n### BadPlacement\n"
        )
        diff_txt = "+++ b/docs/content/processors.md\n@@ -5,0 +6,1 @@\n+### BadPlacement\n"
        findings = audit_diff_static(
            diff_txt,
            [("M", "docs/content/processors.md")],
            pr_label="#241",
            read_head_file=lambda p: doc_bad,
        )
        self.assertIn("PROCESSORS_DOC_PLACEMENT", {f.code for f in findings})

        doc_ok = (
            "## Supported processors\n\n### GoodPlacement\n\n"
            "## Combining several processors\n"
        )
        diff_ok = "+++ b/docs/content/processors.md\n@@ -2,0 +3,1 @@\n+### GoodPlacement\n"
        findings_ok = audit_diff_static(
            diff_ok,
            [("M", "docs/content/processors.md")],
            pr_label="#241",
            read_head_file=lambda p: doc_ok,
        )
        self.assertNotIn("PROCESSORS_DOC_PLACEMENT", {f.code for f in findings_ok})


class TestPrAuditGitIntegration(unittest.TestCase):
    def test_audit_git_pr_catches_conflicts_missing_symbol_and_loc_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.email", "test@example.com")
            _git(repo, "config", "user.name", "Test")
            (repo / "include" / "rfl").mkdir(parents=True)
            (repo / "include" / "rfl" / "Foo.hpp").write_text(
                "namespace rfl::internal { int real_fn() { return 1; } }\n", encoding="utf-8"
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "base")

            # Feature branch modifying Foo.hpp + adding new test file
            _git(repo, "checkout", "-b", "feat")
            (repo / "include" / "rfl" / "Foo.hpp").write_text(
                "namespace rfl::internal { int real_fn() { return std::min(1, 2); } }\n",
                encoding="utf-8",
            )
            (repo / "tests").mkdir()
            (repo / "tests" / "test_leak.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "feat")

            # Diverge main on same line to trigger merge-tree conflict
            _git(repo, "checkout", "main")
            (repo / "include" / "rfl" / "Foo.hpp").write_text(
                "namespace rfl::internal { int real_fn() { return 999; } }\n", encoding="utf-8"
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "main diverge")

            desc = "Uses `rfl::internal::nonexistent_helper`.\n"
            findings = audit_git_pr(
                repo / ".git",
                "main",
                "feat",
                pr_label="#777",
                desc_text=desc,
                expected_prod_loc="+99/-0",
                expected_files=5,
            )
            codes = {f.code for f in findings}
            self.assertIn("NEW_TEST_FILE", codes)
            self.assertIn("NOMINMAX_HAZARD", codes)
            self.assertIn("MANIFEST_LOC_DRIFT", codes)
            self.assertIn("MANIFEST_FILES_DRIFT", codes)
            self.assertIn("MISSING_SYMBOL_REF", codes)
            self.assertIn("MERGE_CONFLICT", codes)

            # Verify a clean non-conflicting branch does NOT emit MERGE_CONFLICT.
            _git(repo, "checkout", "-b", "clean_feat", "main")
            (repo / "include" / "rfl" / "Bar.hpp").write_text(
                "namespace rfl::internal { int bar_fn() { return (std::min)(1, 2); } }\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "clean feat")
            clean_findings = audit_git_pr(
                repo / ".git",
                "main",
                "clean_feat",
                pr_label="#778",
                desc_text="Calls `rfl::internal::bar_fn`.\n",
                expected_prod_loc="+1/-0",
                expected_files=1,
            )
            self.assertEqual(clean_findings, [])

    def test_extract_compilable_cpp_snippets(self) -> None:
        md = (
            "```cpp\n// Before: bad\n// After: good\n```\n"
            "```cpp\n#include <rfl.hpp>\nstruct S { int x = 1; };\n```\n"
            "```cpp\n#include <rfl.hpp>\n// ...\n```\n"
            "```cpp\n// compile-check\nint x = 1;\n```\n"
        )
        snips = extract_compilable_cpp_snippets(md)
        self.assertEqual(len(snips), 2)
        self.assertIn("struct S", snips[0][1])
        self.assertIn("// compile-check", snips[1][1])


class TestQualifyHelpers(unittest.TestCase):
    def test_discover_installed_formats_in_synthetic_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pfx = root / "prefix"
            (pfx / "share" / "yaml-cpp").mkdir(parents=True)
            (pfx / "share" / "bson-2.5.9").mkdir(parents=True)
            (pfx / "share" / "capnproto").mkdir(parents=True)
            (pfx / "share" / "jsoncons").mkdir(parents=True)
            (pfx / "lib" / "x86_64-linux-gnu" / "cmake" / "GTest").mkdir(parents=True)

            disc = discover_installed_formats(
                "linux",
                work_dir=root / "work",
                corpus_root=root,
                env={},
                extra_prefixes=[pfx],
            )
            self.assertIn("yaml", disc.found)
            self.assertIn("bson", disc.found)
            self.assertIn("capnproto", disc.found)
            self.assertIn("cbor", disc.found)
            self.assertIn("ubjson", disc.found)
            self.assertTrue(disc.gtest_found)
            self.assertIn(pfx.resolve(), disc.prefix_paths)

    def test_classify_compiler_and_header_format_mapping(self) -> None:
        self.assertEqual(_classify_compiler("/opt/llvm-23/bin/clang++", "clang version 23.1.6"), ("clang", False, False))
        self.assertEqual(_classify_compiler("/usr/bin/clang++-15", "Ubuntu clang version 15.0.7"), ("clang", False, True))
        self.assertEqual(_classify_compiler("/usr/bin/clang++", "Apple clang version 15.0.0"), ("clang", False, False))
        self.assertEqual(_classify_compiler("g++-13", "g++-13 (Ubuntu) 13.4.0"), ("gcc", False, False))
        self.assertEqual(_classify_compiler("cl.exe", "Microsoft (R) C/C++ Optimizing Compiler"), ("msvc", True, False))

        self.assertEqual(_header_required_format("include/rfl/capnproto/Reader.hpp"), "capnproto")
        self.assertEqual(_header_required_format("include/rfl/flexbuf/Writer.hpp"), "flexbuffers")
        self.assertIsNone(_header_required_format("include/rfl/AllOf.hpp"))

    def test_compiler_symlink_preserves_cxx_driver_name(self) -> None:
        from workbench.qualify import discover_qualify_compilers

        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            real_bin = bin_dir / "clang-23"
            real_bin.write_text("#!/bin/sh\necho 'clang version 23.1.6'\n", encoding="utf-8")
            real_bin.chmod(0o755)
            cxx_link = bin_dir / "clang++"
            c_link = bin_dir / "clang"
            cxx_link.symlink_to(real_bin)
            c_link.symlink_to(real_bin)

            specs, _ = discover_qualify_compilers(
                "linux",
                env={"PATH": str(bin_dir)},
                explicit_compilers=[str(cxx_link)],
            )
            self.assertEqual(len(specs), 1)
            self.assertEqual(specs[0].name, "clang++")
            self.assertTrue(specs[0].cxx.endswith("/clang++"))
            self.assertIsNotNone(specs[0].cc)
            self.assertTrue(specs[0].cc.endswith("/clang"))

    def test_find_polluted_install_cmake_files_ignores_file_set_headers(self) -> None:
        from workbench.qualify import _find_polluted_install_cmake_files

        with tempfile.TemporaryDirectory() as tmp:
            pfx = Path(tmp)
            clean = pfx / "clean-exports.cmake"
            clean.write_text(
                'set_target_properties(reflectcpp::reflectcpp PROPERTIES\n'
                '  INTERFACE_INCLUDE_DIRECTORIES "${_IMPORT_PREFIX}/include"\n'
                ')\n'
                '# FILE_SET header path:\n'
                'list(APPEND _cmake_expected_files "${_IMPORT_PREFIX}/include/rfl/thirdparty/ctre.hpp")\n',
                encoding="utf-8",
            )
            self.assertEqual(_find_polluted_install_cmake_files(pfx), [])

            bad = pfx / "bad-exports.cmake"
            bad.write_text(
                'set_target_properties(reflectcpp::reflectcpp PROPERTIES\n'
                '  INTERFACE_INCLUDE_DIRECTORIES "${_IMPORT_PREFIX}/include;${_IMPORT_PREFIX}/include/rfl/thirdparty"\n'
                ')\n',
                encoding="utf-8",
            )
            self.assertEqual(_find_polluted_install_cmake_files(pfx), ["bad-exports.cmake"])

    def test_render_and_merge_cross_platform_receipts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            r_lin = {
                "schema_version": 1,
                "overall": "PASS",
                "profile": "fast",
                "host": {"platform": "linux", "arch": "x86_64", "os_release": "Linux 6.8"},
                "candidate": {"spec": "queue/pr-408", "rev": "34a9dbee"},
                "compilers": [{"name": "clang++"}],
                "formats": {"found": {"yaml": "/usr"}, "missing": ["toml"]},
                "summary": {"total": 2, "passed": 2, "failed": 0, "warned": 0, "skipped": 0},
                "checks": [
                    {"stage": "hostile-headers", "name": "NOMINMAX+Qt", "status": "PASS", "duration_sec": 1.2, "detail": ""},
                    {"stage": "cmake-abi", "name": "DSO leak", "status": "PASS", "duration_sec": 4.0, "detail": "0 leaked"},
                ],
            }
            r_win = {
                "schema_version": 1,
                "overall": "FAIL",
                "profile": "fast",
                "host": {"platform": "windows", "arch": "AMD64", "os_release": "Windows 11"},
                "candidate": {"spec": "queue/pr-408", "rev": "34a9dbee"},
                "compilers": [{"name": "cl.exe"}],
                "formats": {"found": {}, "missing": ["yaml"]},
                "summary": {"total": 2, "passed": 1, "failed": 1, "warned": 0, "skipped": 0},
                "checks": [
                    {"stage": "hostile-headers", "name": "NOMINMAX+Qt", "status": "FAIL", "duration_sec": 2.1, "detail": "C2589 min macro"},
                    {"stage": "cmake-abi", "name": "DSO leak", "status": "PASS", "duration_sec": 5.5, "detail": ""},
                ],
            }
            md_win = render_qualify_markdown(r_win)
            self.assertIn("## Failure Details", md_win)
            self.assertIn("C2589 min macro", md_win)

            p1 = root / "lin.json"
            p2_dir = root / "win_run"
            p2_dir.mkdir()
            p1.write_text(json.dumps(r_lin), encoding="utf-8")
            (p2_dir / "qualify.json").write_text(json.dumps(r_win), encoding="utf-8")

            merged, md = merge_qualify_receipts([p1, p2_dir])
            self.assertEqual(merged["overall"], "FAIL")
            self.assertIn("linux/x86_64", md)
            self.assertIn("windows/AMD64", md)
            self.assertIn("**FAIL**", md)

    def test_cli_parser_accepts_qualify_and_queue_validate_audit(self) -> None:
        parser = wb.build_parser()
        ns_q = parser.parse_args(
            ["qualify", "origin/queue/x", "--vs", "origin/main", "--profile", "fast", "--jobs", "1", "--nice", "10", "--dry-run"]
        )
        self.assertEqual(ns_q.cmd, "qualify")
        self.assertEqual(ns_q.vs, "origin/main")
        self.assertEqual(ns_q.jobs, 1)
        self.assertEqual(ns_q.nice, 10)
        self.assertTrue(ns_q.dry_run)

        ns_m = parser.parse_args(["qualify", "--merge", "a.json", "b.json", "-o", "matrix.md"])
        self.assertEqual(ns_m.merge, ["a.json", "b.json"])
        self.assertEqual(ns_m.output, "matrix.md")

        ns_v = parser.parse_args(["queue", "validate", "--audit", "--pr", "408", "--json"])
        self.assertEqual(ns_v.queue_action, "validate")
        self.assertTrue(ns_v.audit)
        self.assertEqual(ns_v.pr, [408])
        self.assertTrue(ns_v.json_out)


if __name__ == "__main__":
    unittest.main()
