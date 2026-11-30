**Problem:** `rfl::Variant::visit` expanded 12 non-short-circuiting fold overloads with `std::optional` boxing, and `rfl::get_if` routed through it. Meanwhile, `TaggedUnion::operator==` nested two visits into $O(K^2)$ instantiations—bloating `libreflectcpp.a` and consumer object files.

```text
Before: 12 do_visit_* fold overloads + std::optional boxing + O(K^2) TaggedUnion::operator==
After:  inline 1/2/3/4/8/16-way SwitchDispatch + O(1) consteval get_if/element_index + O(K) operator==
```

- **Measured wins** (Clang 23 / GCC 13 `-O3` — [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)):
  - Runtime: `TaggedUnion::operator==` **7.27x** faster; `visit()` **1.01x–1.14x**
  - Size: variant symbols **-17%** / **-6%**; code+data **-34.9%** / **-9.8%**; `libreflectcpp.a` **-20.6%** (`1.63 → 1.29 MiB`)
- Preserves non-ref-qualified `visit()` compatibility while supporting void, reference, and non-movable returns; fixes `swap`, `emplace<I>`, and copy/assign edge cases.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `hudson-trading/slang-server` | [`LspTypes.h#L3816-L3976`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/LspTypes.h#L3816-L3976) | Shrinks variant code/symbols across 412 sites. |
| `FANUC-CORPORATION/fanuc_driver` | [`rmi/packets.hpp#L641-L666`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/include/rmi/packets.hpp#L641-L666) | Shrinks `rmi` binary `-8.9%` across 192 packets. |
