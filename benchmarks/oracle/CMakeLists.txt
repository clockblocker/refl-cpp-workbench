cmake_minimum_required(VERSION 3.23)
project(refl_cpp_workbench_oracle LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED WORKBENCH_REFLECTCPP_DIR)
    message(FATAL_ERROR "WORKBENCH_REFLECTCPP_DIR must point to a reflect-cpp checkout")
endif()

option(ORACLE_ENABLE_SANITIZERS "Enable ASan + UBSan on oracle targets" OFF)

set(REFLECTCPP_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON ON CACHE BOOL "" FORCE)

add_subdirectory("${WORKBENCH_REFLECTCPP_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/reflect-cpp" EXCLUDE_FROM_ALL)

set(_oracle_san_compile_flags "")
set(_oracle_san_link_flags "")
if(ORACLE_ENABLE_SANITIZERS)
    if(MSVC)
        list(APPEND _oracle_san_compile_flags /fsanitize=address)
    else()
        list(APPEND _oracle_san_compile_flags
            -fsanitize=address,undefined
            -fno-omit-frame-pointer
            -fno-sanitize-recover=all
        )
        list(APPEND _oracle_san_link_flags
            -fsanitize=address,undefined
            -fno-omit-frame-pointer
            -fno-sanitize-recover=all
        )
    endif()
endif()

# 1. Differential oracle: TableStructParser vs NamedTupleParser
# Split into small TUs (at most 1-4 wide structs per TU) so NamedTupleParser's
# O(N^2) baseline stays comfortably < 1.5 GiB RSS per TU under ASan + UBSan
# when built strictly sequentially at `-j1`.
add_executable(wb_diff_oracle
    diff_oracle.cpp
    diff_oracle_handcrafted_b.cpp
    diff_oracle_gen_small_a.cpp
    diff_oracle_gen_small_b.cpp
    diff_oracle_gen_w24.cpp
    diff_oracle_gen_w32_a.cpp
    diff_oracle_gen_w32_b.cpp
    diff_oracle_gen_w48.cpp
    diff_oracle_gen_w64_plain.cpp
    diff_oracle_gen_w64_rich.cpp
    diff_oracle_gen_w64_flatten.cpp
    diff_oracle_gen_w64_extra.cpp
    diff_oracle_gen_w64_moveonly.cpp
    diff_oracle_gen_seeded.cpp
)
target_include_directories(wb_diff_oracle PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
set_source_files_properties(diff_oracle.cpp PROPERTIES COMPILE_DEFINITIONS REFLECTCPP_C_ARRAYS_OR_INHERITANCE)
target_link_libraries(wb_diff_oracle PRIVATE reflectcpp)
target_compile_options(wb_diff_oracle PRIVATE ${_oracle_san_compile_flags})
target_link_options(wb_diff_oracle PRIVATE ${_oracle_san_link_flags})

# 2. Custom external Reader/Writer contract test
add_executable(wb_custom_backend_contract
    custom_backend_contract.cpp
)
target_include_directories(wb_custom_backend_contract PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
target_compile_definitions(wb_custom_backend_contract PRIVATE REFLECTCPP_C_ARRAYS_OR_INHERITANCE)
target_link_libraries(wb_custom_backend_contract PRIVATE reflectcpp)
target_compile_options(wb_custom_backend_contract PRIVATE ${_oracle_san_compile_flags})
target_link_options(wb_custom_backend_contract PRIVATE ${_oracle_san_link_flags})

if(MSVC)
    foreach(t IN ITEMS wb_diff_oracle wb_custom_backend_contract)
        target_compile_options(${t} PRIVATE /utf-8 /bigobj)
    endforeach()
endif()

enable_testing()
add_test(NAME wb_diff_oracle COMMAND wb_diff_oracle)
add_test(NAME wb_custom_backend_contract COMMAND wb_custom_backend_contract)
