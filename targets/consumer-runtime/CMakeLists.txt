cmake_minimum_required(VERSION 3.20)
project(wb_consumer_runtime LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED WORKBENCH_REFLECTCPP_DIR)
    message(FATAL_ERROR "WORKBENCH_REFLECTCPP_DIR must point to a reflect-cpp checkout")
endif()

if(NOT DEFINED WORKBENCH_WORK_DIR)
    get_filename_component(WORKBENCH_WORK_DIR "${CMAKE_CURRENT_LIST_DIR}/../../.work" ABSOLUTE)
endif()
if(NOT DEFINED WORKBENCH_REPOS_DIR)
    set(WORKBENCH_REPOS_DIR "${WORKBENCH_WORK_DIR}/repos")
endif()

set(MOQX_DIR "${WORKBENCH_REPOS_DIR}/moqx")
set(SLANG_DIR "${WORKBENCH_REPOS_DIR}/slang-server")
set(FANUC_DIR "${WORKBENCH_REPOS_DIR}/fanuc-libs")
set(WOLF_DIR "${WORKBENCH_REPOS_DIR}/wolf")

set(WB_HAS_MOQX OFF)
if(EXISTS "${MOQX_DIR}/src/config/loader/ParsedConfig.h" AND EXISTS "${MOQX_DIR}/config.example.yaml")
    set(WB_HAS_MOQX ON)
endif()

set(WB_HAS_SLANG OFF)
if(EXISTS "${SLANG_DIR}/include/lsp/LspTypes.h" AND EXISTS "${SLANG_DIR}/include/Config.h")
    set(WB_HAS_SLANG ON)
endif()

set(WB_HAS_FANUC OFF)
if(EXISTS "${FANUC_DIR}/fanuc_libs/rmi/include/rmi/packets.hpp"
   AND EXISTS "${FANUC_DIR}/fanuc_libs/gpio_config/include/gpio_config/gpio_config.hpp"
   AND EXISTS "${FANUC_DIR}/fanuc_hardware_interface/config/example_gpio_config.yaml")
    set(WB_HAS_FANUC ON)
endif()

set(WB_HAS_WOLF OFF)
if(EXISTS "${WOLF_DIR}/src/moonlight-server/state/serialised_config.hpp"
   AND EXISTS "${WOLF_DIR}/src/moonlight-server/state/default/config.v7.toml")
    set(WB_HAS_WOLF ON)
endif()

# Wire yaml-cpp without network/vcpkg (system package or fanuc-libs bundled submodule)
set(WB_ENABLE_YAML OFF)
if(WB_HAS_MOQX OR WB_HAS_FANUC)
    find_package(yaml-cpp CONFIG QUIET)
    if(TARGET yaml-cpp::yaml-cpp OR TARGET yaml-cpp)
        set(WB_ENABLE_YAML ON)
    elseif(EXISTS "${FANUC_DIR}/fanuc_libs/dependencies/yaml-cpp/CMakeLists.txt")
        set(YAML_CPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
        set(YAML_CPP_BUILD_TOOLS OFF CACHE BOOL "" FORCE)
        set(YAML_CPP_BUILD_CONTRIB OFF CACHE BOOL "" FORCE)
        set(YAML_CPP_INSTALL OFF CACHE BOOL "" FORCE)
        add_subdirectory(
            "${FANUC_DIR}/fanuc_libs/dependencies/yaml-cpp"
            "${CMAKE_CURRENT_BINARY_DIR}/yaml-cpp"
            EXCLUDE_FROM_ALL
        )
        set(WB_ENABLE_YAML ON)
    else()
        message(WARNING "yaml-cpp not found; disabling moqx and fanuc YAML consumer benchmarks")
        set(WB_HAS_MOQX OFF)
    endif()
endif()

# Wire header-only toml++ without network/vcpkg (system package or Wolf FetchContent cache)
set(WB_ENABLE_TOML OFF)
if(WB_HAS_WOLF)
    find_package(tomlplusplus CONFIG QUIET)
    if(TARGET tomlplusplus::tomlplusplus)
        set(WB_ENABLE_TOML ON)
    elseif(EXISTS "${WORKBENCH_WORK_DIR}/caches/fetchcontent/wolf/tomlplusplus-src/include/toml++/toml.hpp")
        add_library(tomlplusplus_local INTERFACE)
        add_library(tomlplusplus::tomlplusplus ALIAS tomlplusplus_local)
        target_include_directories(
            tomlplusplus_local SYSTEM INTERFACE
            "${WORKBENCH_WORK_DIR}/caches/fetchcontent/wolf/tomlplusplus-src/include"
        )
        set(WB_ENABLE_TOML ON)
    else()
        message(WARNING "tomlplusplus not found; disabling wolf TOML consumer benchmark")
        set(WB_HAS_WOLF OFF)
    endif()
endif()

set(REFLECTCPP_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON ON CACHE BOOL "" FORCE)
set(REFLECTCPP_YAML ${WB_ENABLE_YAML} CACHE BOOL "" FORCE)
set(REFLECTCPP_TOML ${WB_ENABLE_TOML} CACHE BOOL "" FORCE)

add_subdirectory("${WORKBENCH_REFLECTCPP_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/reflect-cpp" EXCLUDE_FROM_ALL)

set(BENCH_SOURCES src/main.cpp)
set(BENCH_DEFS "")

if(WB_HAS_MOQX)
    list(APPEND BENCH_SOURCES src/bench_moqx.cpp)
    list(APPEND BENCH_DEFS
        WB_HAS_MOQX=1
        "WB_MOQX_EXAMPLE_YAML=\"${MOQX_DIR}/config.example.yaml\""
    )
endif()

if(WB_HAS_SLANG)
    list(APPEND BENCH_SOURCES src/bench_slang.cpp)
    list(APPEND BENCH_DEFS WB_HAS_SLANG=1)
endif()

if(WB_HAS_FANUC)
    list(APPEND BENCH_SOURCES src/bench_fanuc.cpp)
    list(APPEND BENCH_DEFS
        WB_HAS_FANUC=1
        "WB_FANUC_GPIO_YAML=\"${FANUC_DIR}/fanuc_hardware_interface/config/example_gpio_config.yaml\""
    )
    if(WB_ENABLE_YAML)
        list(APPEND BENCH_DEFS WB_FANUC_HAS_YAML=1)
    endif()
endif()

if(WB_HAS_WOLF)
    list(APPEND BENCH_SOURCES src/bench_wolf.cpp)
    list(APPEND BENCH_DEFS
        WB_HAS_WOLF=1
        "WB_WOLF_CONFIG_V7_TOML=\"${WOLF_DIR}/src/moonlight-server/state/default/config.v7.toml\""
    )
endif()

add_executable(wb_consumer_runtime ${BENCH_SOURCES})
target_compile_definitions(wb_consumer_runtime PRIVATE ${BENCH_DEFS})
target_include_directories(wb_consumer_runtime PRIVATE "${CMAKE_CURRENT_LIST_DIR}/src")
target_link_libraries(wb_consumer_runtime PRIVATE reflectcpp)

# Per-TU include directories so each real consumer's verbatim headers resolve cleanly
if(WB_HAS_MOQX)
    set_source_files_properties(src/bench_moqx.cpp PROPERTIES
        INCLUDE_DIRECTORIES "${CMAKE_CURRENT_LIST_DIR}/src;${MOQX_DIR}/src"
    )
endif()

if(WB_HAS_SLANG)
    set(WB_SLANG_INC_DIRS
        "${CMAKE_CURRENT_LIST_DIR}/src"
        "${CMAKE_CURRENT_LIST_DIR}/stubs"
        "${SLANG_DIR}/include"
        "${SLANG_DIR}/include/lsp"
    )
    find_package(fmt CONFIG QUIET)
    if(TARGET fmt::fmt-header-only)
        target_link_libraries(wb_consumer_runtime PRIVATE fmt::fmt-header-only)
    elseif(TARGET fmt::fmt)
        target_link_libraries(wb_consumer_runtime PRIVATE fmt::fmt)
    else()
        find_path(WB_FMT_INCLUDE_DIR fmt/format.h HINTS /opt/homebrew/include /usr/local/include)
        if(WB_FMT_INCLUDE_DIR)
            list(APPEND WB_SLANG_INC_DIRS "${WB_FMT_INCLUDE_DIR}")
        endif()
    endif()
    set_source_files_properties(src/bench_slang.cpp PROPERTIES
        INCLUDE_DIRECTORIES "${WB_SLANG_INC_DIRS}"
    )
endif()

if(WB_HAS_FANUC)
    set_source_files_properties(src/bench_fanuc.cpp PROPERTIES
        INCLUDE_DIRECTORIES "${CMAKE_CURRENT_LIST_DIR}/src;${FANUC_DIR}/fanuc_libs/rmi/include;${FANUC_DIR}/fanuc_libs/gpio_config/include"
    )
endif()

if(WB_HAS_WOLF)
    set_source_files_properties(src/bench_wolf.cpp PROPERTIES
        INCLUDE_DIRECTORIES "${CMAKE_CURRENT_LIST_DIR}/src;${CMAKE_CURRENT_LIST_DIR}/stubs;${WOLF_DIR}/src/moonlight-server"
    )
endif()

enable_testing()
add_test(NAME consumer_runtime_smoke COMMAND wb_consumer_runtime)
