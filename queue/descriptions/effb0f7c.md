**Problem:** Mirroring `7003ead7` on the read side, `ViewReader` and `ViewReaderWithDefault` instantiated per-field read, move, error, and extra-field helpers inside templates parameterized on the full `ViewType`—driving $O(N^2)$ symbol and DWARF bloat on wide structs.

```text
Before (O(N^2) read-side symbol & DWARF growth):
  ViewReader<R, W, ViewType, Ps>::assign_if_field_matches<i>  // repeats full ViewType per field
  ViewReader<R, W, ViewType, Ps>::move_field                  // duplicated per enclosing struct

After (O(N) isolated helpers, shared across structs):
  assign_uninitialized_view_field<R, W, FieldType, Ps>        // keyed on 1 field type only
  placement_move_field<Target, Source> / move_assign_field    // reused across all structs
```

- Lifts per-field reading, placement-move, move-assign, cold error recording, and extra-field insertion into free templates decoupled from the enclosing `ViewType`.
- Keeps linear field-name dispatch (`<= 4` inline, `> 4` out-of-line) without capture-lambda wrappers, creating the seam for `32f5fcfb` while stacking cleanly on `03c10308`.
