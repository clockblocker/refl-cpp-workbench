"""Conservative name matching across compiler stages."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bssan.identity import match_families


class TestIdentityMatching(unittest.TestCase):
    def match(self, frontend, optimizer, elf):
        groups = match_families(frontend, optimizer, elf)
        for stage, source in [("frontend", frontend), ("optimizer", optimizer), ("elf", elf)]:
            # Every source identity has exactly one owner, even on collisions.
            self.assertCountEqual([g[stage] for g in groups if g[stage] is not None], source)
        return groups

    def test_exact_and_normalized_pairs(self):
        for name, opt, elf in [
            ("ns::exact", "ns::exact", "ns::exact"),
            ("ns::fn<...>", "void ns::fn<...>(...)", "ns::fn<...>(...)"),
            ("ns::lookup", "auto ns::lookup(const int&) noexcept -> int", "int ns::lookup(int const&)"),
            ("std::less<...>::operator(...)", "bool std::less<...>::operator(...)(...) const",
             "bool std::less<...>::operator()(...) const"),
            ("ns::Result<...>::operator bool", "ns::Result<...>::operator bool(...) const", None),
            ("ns::Result<...>::operator&&", "ns::Result<...>::operator&&(...)", None),
            ("ns::read", "char const* ns::read(...)", None),
            ("std::optional<...>::emplace<...>",
             "std::enable_if<...>::type std::optional<...>::emplace<...>(...)", None),
            ("std::basic_string<...>::_M_mutate", "std::__cxx11::basic_string<...>::_M_mutate(...)", None),
            ("(...)::anon_helper<...>", "void (...)::anon_helper<...>(...)", None),
        ]:
            with self.subTest(name=name):
                row, = self.match({("InstantiateFunction", name)}, {opt}, {elf} if elf else set())
                self.assertEqual(row["match"], "exact" if name == opt else "normalized")
        pair, = self.match(set(), {"helper"}, {"helper"})
        self.assertEqual(pair["match"], "exact")

    def test_namespace_abi_symbols_and_template_distinctions(self):
        fe = {("InstantiateClass", "ns::Widget<...>"), ("InstantiateFunction", "ns::work<...>")}
        opt = {"other::work<...>(...)", "void ns::work(...)"}
        elf = {"vtable for ns::Widget<...>", "typeinfo for ns::Widget<...>",
               "guard variable for ns::Widget<...>", "ns::Widget<...>::name_", ".L.str.1"}
        groups = self.match(fe, opt, elf)
        self.assertEqual(len(groups), len(fe) + len(opt) + len(elf))
        self.assertTrue(all(g["match"] == "unmatched" for g in groups))

    def test_kind_collisions_keep_optimizer_and_elf_pair(self):
        for name in ("ns::run", "void ns::run(...)"):
            fe = {(kind, "ns::run") for kind in ("InstantiateClass", "InstantiateFunction")}
            groups = self.match(fe, {name}, {name})
            self.assertEqual(len(groups), 3)
            self.assertTrue(all(g["match"] == "ambiguous" for g in groups))
            pair, = [g for g in groups if not g["frontend"]]
            self.assertEqual(pair["optimizer"], pair["elf"])

    def test_overloads_cannot_be_paired_by_elimination(self):
        opt = {"void ns::fn(int)", "void ns::fn(double)"}
        elf = {"void ns::fn(int)", "void ns::fn(float)"}
        groups = self.match(set(), opt, elf)
        self.assertEqual({(g["optimizer"], g["elf"]): g["match"] for g in groups}, {
            ("void ns::fn(int)", "void ns::fn(int)"): "exact",
            ("void ns::fn(double)", None): "ambiguous",
            (None, "void ns::fn(float)"): "ambiguous",
        })

    def test_conflicting_signatures_even_with_one_per_stage(self):
        for opt, elf in [("int ns::f(...)", "void ns::f(...)"),
                         ("ns::f(...) &", "ns::f(...) &&"),
                         ("void ns::f(int)", "void ns::f(double)")]:
            groups = self.match({("InstantiateFunction", "ns::f")}, {opt}, {elf})
            self.assertEqual(len(groups), 3)
            self.assertTrue(all(g["match"] == "ambiguous" for g in groups))

    def test_nested_closures_need_a_unique_parent(self):
        parent = "ns::work<...>"
        nested = "ns::work(...)::(...)::operator(...)(...)::(...)::operator(...)<...>"
        gnu = "void ns::work<...>(...)::{lambda(...)#1}::operator(...)<...>(...) const"
        orphan = "void ns::missing(...)::'lambda0'(...)::operator(...) const"
        fe = {("InstantiateFunction", parent), ("InstantiateFunction", nested)}
        groups = self.match(fe, {gnu, orphan}, {orphan})
        self.assertCountEqual([r["related_to"] for r in groups], [parent, parent, None, None])
        fe.add(("InstantiateFunction", "ns::work"))
        ambiguous = self.match(fe, set(), set())
        self.assertTrue(all(r["related_to"] is None for r in ambiguous))
