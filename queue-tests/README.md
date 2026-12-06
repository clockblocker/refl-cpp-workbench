# Upstream Queue External Test Suite (`queue-tests/`)

Standalone GoogleTest / CTest suite holding the **67 active test files** (+ 3 parked in `parked/`) for [`clockblocker/reflect-cpp`](https://github.com/clockblocker/reflect-cpp) `upstream-queue` PRs.

Keeping exhaustive regression, edge-case, and scale tests here keeps `upstream-queue` diffs focused on production library code (while `upstream-queue` retains only the minimal upstream-CI compatibility updates to existing tests). When an upstream maintainer requests focused tests for an individual PR, copy or link the relevant file from this directory.

## Build & Run

```bash
# Core suites (Generic, JSON, CLI, C-arrays/inheritance, header-only linkage)
cmake -S queue-tests -B build-queue-tests -G Ninja \
  -DREFLECTCPP_SOURCE_DIR=/path/to/reflect-cpp \
  -DCMAKE_BUILD_TYPE=Release
cmake --build build-queue-tests -j
ctest --test-dir build-queue-tests --output-on-failure

# Enable optional format suites as needed (YAML, XML, BSON, CBOR, FlexBuffers, UBJSON, Avro, Cap'n Proto)
cmake -S queue-tests -B build-queue-tests -G Ninja \
  -DREFLECTCPP_SOURCE_DIR=/path/to/reflect-cpp \
  -DQUEUE_TESTS_ALL_FORMATS=ON \
  -DCMAKE_PREFIX_PATH=/path/to/deps-prefix
```

## Test Inventory

| Test File | Lines | Covers PR / Change |
| :--- | ---: | :--- |
| [`avro/test_description_deprecated_named_type.cpp`](./avro/test_description_deprecated_named_type.cpp) | 67 | fix(schema): unwrap Type::Description and Type::Deprecated in Avro and Cap'n Proto helpers |
| [`bson/test_large_nested_objects.cpp`](./bson/test_large_nested_objects.cpp) | 95 | perf(formats): O(1) Cap'n Proto union discriminant, O(log M) flexbuf/cbor/ubjson object lookup, and O(D) BSON Writer stack |
| [`capnproto/test_description_deprecated_named_type.cpp`](./capnproto/test_description_deprecated_named_type.cpp) | 80 | fix(schema): unwrap Type::Description and Type::Deprecated in Avro and Cap'n Proto helpers |
| [`capnproto/test_enum_name_sanitization.cpp`](./capnproto/test_enum_name_sanitization.cpp) | 82 | fix(capnproto): sanitize non-identifier Literal names in generated enum schemas |
| [`capnproto/test_error_safety.cpp`](./capnproto/test_error_safety.cpp) | 199 | fix(capnproto): return rfl::Error on Cap'n Proto reader exceptions |
| [`capnproto/test_fast_dynamic_paths.cpp`](./capnproto/test_fast_dynamic_paths.cpp) | 232 | perf(capnproto): positional DynamicStruct writes, hoisted map handles, and length-aware Text |
| [`capnproto/test_large_union.cpp`](./capnproto/test_large_union.cpp) | 183 | perf(formats): O(1) Cap'n Proto union discriminant, O(log M) flexbuf/cbor/ubjson object lookup, and O(D) BSON Writer stack |
| [`capnproto/test_numeric_list_fast_path.cpp`](./capnproto/test_numeric_list_fast_path.cpp) | 289 | perf(capnproto): typed capnp::List<T> fast path for numeric vectors and arrays |
| [`capnproto/test_unpacked_and_options.cpp`](./capnproto/test_unpacked_and_options.cpp) | 375 | feat(capnproto): add capnp::ReaderOptions overloads and unpacked flat-array read/write |
| [`capnproto/test_vectorstring.cpp`](./capnproto/test_vectorstring.cpp) | 190 | fix(capnproto): support rfl::Vectorstring in struct fields and unions |
| [`cbor/test_object_lookup.cpp`](./cbor/test_object_lookup.cpp) | 73 | perf(formats): O(1) Cap'n Proto union discriminant, O(log M) flexbuf/cbor/ubjson object lookup, and O(D) BSON Writer stack |
| [`cli/test_nested_prefixes_and_scale.cpp`](./cli/test_nested_prefixes_and_scale.cpp) | 493 | perf(cli): lower_bound prefix skipping in cli::Reader, O(F) usage positionals, and O(F) option/usage symbols |
| [`cli/test_usage.cpp`](./cli/test_usage.cpp) | 410 | feat(cli): add rfl::cli::usage to generate usage and help text (#692) |
| [`cli/test_usage_options.cpp`](./cli/test_usage_options.cpp) | 79 | feat(cli): add rfl::cli::usage to generate usage and help text (#692) |
| [`flexbuffers/test_object_lookup.cpp`](./flexbuffers/test_object_lookup.cpp) | 82 | perf(formats): O(1) Cap'n Proto union discriminant, O(log M) flexbuf/cbor/ubjson object lookup, and O(D) BSON Writer stack |
| [`generic/test_enum_queue.cpp`](./generic/test_enum_queue.cpp) | 55 | fix(enums): backport enchantum MSVC 64-bit enum cast suffix fix |
| [`generic/test_generic_zero_copy.cpp`](./generic/test_generic_zero_copy.cpp) | 240 | perf(generic): eliminate O(N*D) subtree deep copies in Generic construction, write, and is_empty |
| [`generic/test_rfl_variant.cpp`](./generic/test_rfl_variant.cpp) | 871 | perf(variant): inline switch-based Variant::visit, O(1) get_if/element_index, and O(K) TaggedUnion::operator== |
| [`generic/test_string_to_enum.cpp`](./generic/test_string_to_enum.cpp) | 243 | feat(enums): accept std::string_view in rfl::string_to_enum (#565) |
| [`generic/test_strings.cpp`](./generic/test_strings.cpp) | 107 | perf(strings): fix O(N^2) replace_all and split and empty-needle infinite loops |
| [`parked/test_tuple_cat.cpp`](./parked/test_tuple_cat.cpp) | 408 | *(parked `#255`)* perf(tuple): single-pass O(N) tuple_cat, move_from_tuple fast path, wrap_in_fields, and concat_literals |
| [`generic/test_tuple_queue.cpp`](./generic/test_tuple_queue.cpp) | 315 | perf(tuple): replace O(N^2) calculate_positions fold and per-index Tuple lambdas |
| [`generic/test_validator_formatting.cpp`](./generic/test_validator_formatting.cpp) | 200 | perf(headers): trim <functional>, <sstream>, and unused <map> from thin headers |
| [`header_only/test_headers_only.cpp`](./header_only/test_headers_only.cpp) | 243 | contract(headers): verify reflectcpp::headers pure header-only linkage without libreflectcpp |
| [`json/test_all_of_queue.cpp`](./json/test_all_of_queue.cpp) | 72 | fix(parsing): prevent std::terminate() at noexcept validation, map-key, and default boundaries |
| [`json/test_case_transform_zero_copy.cpp`](./json/test_case_transform_zero_copy.cpp) | 223 | perf(processors): eliminate redundant Tuple round-trip copies in case-transform processors |
| [`parked/test_define_builders_and_remove_fields.cpp`](./parked/test_define_builders_and_remove_fields.cpp) | 227 | *(parked `#259`)* perf(internal): O(N) remove_fields and balanced define_* type builders |
| [`json/test_enum_names.cpp`](./json/test_enum_names.cpp) | 471 | feat(enums): add rfl::EnumNames<E> per-enum wire-name trait (#106) |
| [`json/test_error_details_queue.cpp`](./json/test_error_details_queue.cpp) | 48 | fix(error): preserve structured Error::details() paths in FieldVariantReader and ParserTaggedUnion |
| [`json/test_extra_fields_key_collision.cpp`](./json/test_extra_fields_key_collision.cpp) | 81 | fix(parsing): capture input keys matching ExtraFields member name |
| [`json/test_field_name_lookup.cpp`](./json/test_field_name_lookup.cpp) | 154 | perf(parsing): add FieldNameLookup cursor-hint and binary-search field dispatch |
| [`json/test_has_default_val.cpp`](./json/test_has_default_val.cpp) | 290 | perf(internal): add apply_to_fields and avoid NamedTuple in HasDefaultVal |
| [`json/test_integer_bounds_schema.cpp`](./json/test_integer_bounds_schema.cpp) | 125 | feat(json-schema): add rfl::IntegerBounds opt-in processor (#683) |
| [`json/test_integers_queue.cpp`](./json/test_integers_queue.cpp) | 50 | fix(json): reject uint64 > INT64_MAX instead of silently wrapping into signed integers |
| [`json/test_invoke_result_decltype.cpp`](./json/test_invoke_result_decltype.cpp) | 205 | fix(headers): replace remaining std::invoke_result with decltype for MSVC 14.52 (#805) |
| [`json/test_json_flags.cpp`](./json/test_json_flags.cpp) | 137 | feat(json): add first-class rfl::json read and write flag constants |
| [`json/test_json_io_and_custom_parser_contracts.cpp`](./json/test_json_io_and_custom_parser_contracts.cpp) | 497 | contract(json): opaque yyjson flags, stream/file I/O, custom from_json_obj/Parser, and Raw edge cases |
| [`json/test_json_schema_one_of.cpp`](./json/test_json_schema_one_of.cpp) | 165 | feat(json-schema): add rfl::VariantsAsOneOf opt-in processor (#375) |
| [`parked/test_json_vm_engine.cpp`](./parked/test_json_vm_engine.cpp) | 738 | *(parked RFC `#269`)* perf(parsing): add compiled hybrid JSON VM engine with direct-buffer writer |
| [`json/test_literal_queue.cpp`](./json/test_literal_queue.cpp) | 320 | perf(literal): O(1) name lookup, O(log N) string lookup, and O(1)-instantiation contains_any/all in rfl::Literal |
| [`json/test_map_reader_hint.cpp`](./json/test_map_reader_hint.cpp) | 312 | perf(parsing): use emplace_hint(end()) for ordered maps in MapReader |
| [`json/test_named_tuple_parser_isolation.cpp`](./json/test_named_tuple_parser_isolation.cpp) | 75 | perf(schema): fast-path scalar defaults in NamedTupleParser::to_schema |
| [`json/test_named_tuple_traits.cpp`](./json/test_named_tuple_traits.cpp) | 400 | perf(named-tuple): O(1)-instantiation find_index, non-recursive find_extra_fields, and fold-based struct traits |
| [`json/test_nth_element_and_field_names.cpp`](./json/test_nth_element_and_field_names.cpp) | 347 | perf(internal): O(1) nth_element/nth_element_t, single-bind C++20 get_field_names, and guaranteed O(N log N) no_duplicate_field_names |
| [`json/test_num_fields.cpp`](./json/test_num_fields.cpp) | 106 | perf(internal): use O(log N) exponential + binary search in cpp20::num_fields |
| [`json/test_one_of_queue.cpp`](./json/test_one_of_queue.cpp) | 41 | fix(validation): fix rfl::OneOf broken .and_then().or_else() composition |
| [`json/test_optional_variant_schema.cpp`](./json/test_optional_variant_schema.cpp) | 51 | fix(json-schema): flatten nested anyOf for optional variants and rfl::Generic |
| [`json/test_parser_trait_contracts.cpp`](./json/test_parser_trait_contracts.cpp) | 683 | contract(parsing): duck-typing negative trait checks, parser arities, and IsReader/IsWriter concepts |
| [`json/test_parsing_dispatch_and_isolation.cpp`](./json/test_parsing_dispatch_and_isolation.cpp) | 609 | perf(parsing): O(1) TupleReader dispatch, strip-name/destructor symbol isolation, stack found_ in ViewReaderWithDefault, and O(1) VectorParser::write size |
| [`json/test_peel_transparent_wrappers.cpp`](./json/test_peel_transparent_wrappers.cpp) | 289 | perf(parsing): peel transparent metadata wrappers before Parser read, write, and to_schema |
| [`json/test_raw.cpp`](./json/test_raw.cpp) | 242 | feat(json): add rfl::json::Raw for passthrough raw JSON values (#368) |
| [`json/test_schema_emitter_contracts.cpp`](./json/test_schema_emitter_contracts.cpp) | 611 | contract(json-schema): exhaustive schema::Type & ValidationType emitter completeness checks |
| [`json/test_schema_scale.cpp`](./json/test_schema_scale.cpp) | 380 | perf(schema): eliminate O(N^2) Object::operator[] schema insertions and unnecessary schema AST copies |
| [`json/test_std_byte_not_enum.cpp`](./json/test_std_byte_not_enum.cpp) | 71 | fix(enums): exclude std::byte from enum traits and ParserEnum dispatch |
| [`json/test_string_literal.cpp`](./json/test_string_literal.cpp) | 128 | feat(reflection): expose public rfl::StringLiteral header and constexpr helpers |
| [`json/test_string_literal_char_pack_fold.cpp`](./json/test_string_literal_char_pack_fold.cpp) | 74 | fix(reflection): avoid char-pack fold in StringLiteral construction |
| [`json/test_struct_lifecycle_and_table_contracts.cpp`](./json/test_struct_lifecycle_and_table_contracts.cpp) | 793 | contract(parsing): strict partial-destruction lifetime, Error::details() paths, 68-field wide struct, and processor matrix |
| [`json/test_tagged_and_field_variant_dispatch.cpp`](./json/test_tagged_and_field_variant_dispatch.cpp) | 281 | perf(parsing): O(log K) lookup and symbol isolation for FieldVariantReader, FieldVariantParser, and ParserTaggedUnion |
| [`json/test_transform_enum_names.cpp`](./json/test_transform_enum_names.cpp) | 135 | feat(enums): add rfl::TransformEnumNames processors (#731) |
| [`json/test_type_name.cpp`](./json/test_type_name.cpp) | 28 | feat(reflection): add public rfl::type_name<T>() and rfl::type_name_v<T> |
| [`json/test_variant_parser_dispatch.cpp`](./json/test_variant_parser_dispatch.cpp) | 189 | perf(parsing): short-circuit dispatch and symbol isolation for ParserVariant, ParserRflVariant, and schemaful::VariantReader |
| [`json_c_arrays_and_inheritance/test_c_array_and_inheritance_traits.cpp`](./json_c_arrays_and_inheritance/test_c_array_and_inheritance_traits.cpp) | 73 | perf(named-tuple): O(1)-instantiation find_index, non-recursive find_extra_fields, and fold-based struct traits |
| [`json_c_arrays_and_inheritance/test_c_array_flatten.cpp`](./json_c_arrays_and_inheritance/test_c_array_flatten.cpp) | 22 | perf(tuple): single-pass O(N) tuple_cat, move_from_tuple fast path, wrap_in_fields, and concat_literals |
| [`json_c_arrays_and_inheritance/test_c_array_has_default_val.cpp`](./json_c_arrays_and_inheritance/test_c_array_has_default_val.cpp) | 33 | perf(internal): add apply_to_fields and avoid NamedTuple in HasDefaultVal |
| [`ubjson/test_object_lookup.cpp`](./ubjson/test_object_lookup.cpp) | 73 | perf(formats): O(1) Cap'n Proto union discriminant, O(log M) flexbuf/cbor/ubjson object lookup, and O(D) BSON Writer stack |
| [`xml/test_array_and_indent_fix.cpp`](./xml/test_array_and_indent_fix.cpp) | 50 | fix(xml): fix get_field_from_array index increment and write() indent forwarding |
| [`yaml/test_generic_deep.cpp`](./yaml/test_generic_deep.cpp) | 37 | perf(generic): eliminate O(N*D) subtree deep copies in Generic construction, write, and is_empty |
| [`yaml/test_integers.cpp`](./yaml/test_integers.cpp) | 222 | fix(yaml): reject negative-to-unsigned wraparound, narrow integer overflow, and uint64_t write wraparound |
| [`yaml/test_non_scalar_keys.cpp`](./yaml/test_non_scalar_keys.cpp) | 122 | fix(yaml): return error on non-scalar mapping keys instead of silently skipping |
| [`yaml/test_recursive_alias.cpp`](./yaml/test_recursive_alias.cpp) | 116 | fix(yaml): guard rfl::yaml::Reader against recursive aliases and out-of-bounds literal marks |
