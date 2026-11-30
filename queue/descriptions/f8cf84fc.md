**Problem:** Per-field write, schema, missing-field, and destructor helpers lived inside templates parameterized on the full struct field pack, so an $N$-field struct emitted $N$ symbols each repeating all $N$ types—causing $O(N^2)$ `.o` and compile-time blowup.

```text
Before (O(N^2) symbol & DWARF growth):
  NamedTupleParser<..., F1, ..., FN>::write_field<i>    // N symbols × N-field pack each
  call_destructor_on_one_if_necessary<ViewType, N, i>   // instantiated even for int/double

After (O(N) isolated helpers, shared across structs):
  write_named_tuple_field<..., FieldType>               // keyed on 1 field type only
  destroy_field_if_set<FieldPtrType>                    // skipped for trivial fields
```

- Lifts per-field write, schema, missing-field, and cleanup helpers into free templates keyed only on each field's type, skips trivial destructors, and drops the per-index flatten helper.
- Zero API change; combined with `34759032` and `4f544fec` (3-run medians vs `main`, [refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34)):
  - Debug `.o` size **-15.0%** (`slang-server`), **-17.5%** (`moqx`), and **-27.1%** (`fanuc_driver`)
  - Release `.o` size **-19.4%** (`wolf`) and compile wall time **-4.4% to -9.9%**
