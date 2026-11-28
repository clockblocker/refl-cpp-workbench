cmake_minimum_required(VERSION 3.23)
project(refl_cpp_workbench_benchmarks LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED WORKBENCH_REFLECTCPP_DIR)
    message(FATAL_ERROR "WORKBENCH_REFLECTCPP_DIR must point to a reflect-cpp checkout")
endif()

set(REFLECTCPP_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON ON CACHE BOOL "" FORCE)

add_subdirectory("${WORKBENCH_REFLECTCPP_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/reflect-cpp" EXCLUDE_FROM_ALL)

# 1. Small compile-time TU
add_library(wb_compile_stress_small STATIC src/compile_stress_small.cpp)
target_include_directories(wb_compile_stress_small PRIVATE src)
target_link_libraries(wb_compile_stress_small PUBLIC reflectcpp)

# 2. Large compile-time scaling TU (many generated structs + variants + validators)
add_library(wb_compile_stress_large STATIC src/compile_stress_large.cpp)
target_include_directories(wb_compile_stress_large PRIVATE src)
target_link_libraries(wb_compile_stress_large PUBLIC reflectcpp)

# 3. Runtime correctness, deterministic JSON golden check, and throughput microbenchmark
add_executable(wb_runtime_golden src/runtime_and_golden.cpp)
target_include_directories(wb_runtime_golden PRIVATE src)
target_link_libraries(wb_runtime_golden PRIVATE reflectcpp wb_compile_stress_small wb_compile_stress_large)

if(MSVC)
    foreach(t IN ITEMS wb_compile_stress_small wb_compile_stress_large wb_runtime_golden)
        target_compile_options(${t} PRIVATE /utf-8 /bigobj)
    endforeach()
endif()

enable_testing()
add_test(NAME wb_runtime_golden_verify COMMAND wb_runtime_golden --verify)
