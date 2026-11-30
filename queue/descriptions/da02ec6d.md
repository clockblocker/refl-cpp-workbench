**Problem:** `rfl::Variant::visit` expanded 12 non-short-circuiting template-fold overloads with `std::optional` return boxing, `rfl::get_if` dispatched through `visit()`, and `TaggedUnion::operator==` nested `lhs.visit(rhs.visit(...))` in $O(K^2)$ template instantiations—inflating both `libreflectcpp.a` and consumer `.o` files.

```text
Before: 12 do_visit_* fold overloads + std::optional boxing + O(K^2) TaggedUnion::operator==
After:  inline 1/2/3/4/8/16-way SwitchDispatch (zero function-pointer trampolines, full inlining),
        O(1) consteval element_index/find_max_size/get_if, and O(K) TaggedUnion::operator==
Measured (Clang 23 / GCC 13 -O3):
  - Runtime: TaggedUnion::operator== 7.27x faster, visit 1.01x-1.14x (zero regression)
  - Size:    Variant syms -17% Clang / -6% GCC, code+data -34.9% Clang / -9.8% GCC,
             libreflectcpp.a archive shrinks -20.6% (1.63 -> 1.29 MiB)
```

- Preserves baseline non-ref-qualified `Variant::visit(F&&)` / `visit(F&&) const` signatures (source-compatible with rvalue `Variant`/`TaggedUnion` `.visit([](auto&){})`) while directly supporting `void`, reference, and non-movable return types ([refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)).
- Fixes `Variant::swap` missing-destroy leak, `copy_from_type` `noexcept` propagation, `emplace<_i>` duplicate-type indexing, and lvalue `operator=(T&&)` copy-and-swap routing.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `hudson-trading/slang-server` | [`include/lsp/LspTypes.h#L3816-L3976`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/LspTypes.h#L3816-L3976) | Shrinks `Variant`/`TaggedUnion` code and symbols across 412 variant sites. |
| `FANUC-CORPORATION/fanuc_driver` | [`fanuc_libs/rmi/include/rmi/packets.hpp#L641-L666`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/include/rmi/packets.hpp#L641-L666) | Shrinks `rmi` binary by `-8.9%` across 192 variant packet definitions. |
| `munich-data-engineering/sqlgen` | [`munich-data-engineering/sqlgen`](https://github.com/munich-data-engineering/sqlgen/tree/265b0a174b661c5905b874f97b064aecb4cded70) | Contributes to `-20.4%` total `.o` and `-11.9%` to `-15.9%` symbol reduction. |
| `NVIDIA/cuda-quantum` | [`NVIDIA/cuda-quantum`](https://github.com/NVIDIA/cuda-quantum/tree/90e4aa08bc016395e03f45ca1e22a437bc8bcadc) | Shrinks `libreflectcpp.a` (`-20.6%`) and `libCUDAQTargetCatalog.a` (`-5.8%`). |
