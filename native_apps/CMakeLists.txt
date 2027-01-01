# Native on-target test applications.
#
# Configure via presets (see CMakePresets.json):
#   cmake --preset linux-x86_64
#   cmake --build --preset linux-x86_64
#   cmake --install build/linux-x86_64 --prefix build/linux-x86_64/dist
#
# The install tree is build/<preset>/dist/<app>/{<binary>,manifest.json}
# with the built target stamped into the manifest by tools/package.py
# (run automatically as part of install). That dist/ tree is what gets
# copied into the ECU image at /opt/ecu/native_apps/.
cmake_minimum_required(VERSION 3.21)
project(native_apps C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

# Target identity, normally set by the toolchain file / preset.
# The manifest stamp and the ECU-side compatibility check use these.
set(NATIVE_TARGET_OS "" CACHE STRING "Target OS: linux | qnx")
set(NATIVE_TARGET_ARCH "" CACHE STRING "Target arch: x86_64 | arm64")
if(NOT NATIVE_TARGET_OS OR NOT NATIVE_TARGET_ARCH)
  message(FATAL_ERROR
    "NATIVE_TARGET_OS/NATIVE_TARGET_ARCH not set. Configure with a "
    "preset, e.g. `cmake --preset linux-x86_64`, so the built target "
    "is known and can be stamped into the app manifest.")
endif()

option(NATIVE_STATIC_LINK
  "Statically link payloads (removes libc version coupling to the \
target rootfs; larger binaries, some glibc features warn)" ON)
if(NATIVE_STATIC_LINK AND CMAKE_SYSTEM_NAME STREQUAL "Linux")
  add_link_options(-static)
endif()

add_compile_options(-Wall -Wextra -Werror)

find_package(Threads REQUIRED)
find_package(Python3 COMPONENTS Interpreter REQUIRED)

add_library(native_app_common STATIC common/native_app_common.c)
target_include_directories(native_app_common PUBLIC common)
target_link_libraries(native_app_common PUBLIC Threads::Threads)

# One subdirectory per native test app. Each defines an executable
# target named after the app and calls native_app_package(<app>).
function(native_app_package app)
  install(TARGETS ${app} RUNTIME DESTINATION ${app})
  install(CODE "
    execute_process(
      COMMAND \"${Python3_EXECUTABLE}\"
        \"${CMAKE_SOURCE_DIR}/tools/package.py\"
        --app \"${app}\"
        --source-manifest \"${CMAKE_CURRENT_SOURCE_DIR}/manifest.json\"
        --dist-dir \"\${CMAKE_INSTALL_PREFIX}/${app}\"
        --target-os \"${NATIVE_TARGET_OS}\"
        --target-arch \"${NATIVE_TARGET_ARCH}\"
      RESULT_VARIABLE _pkg_rc)
    if(NOT _pkg_rc EQUAL 0)
      message(FATAL_ERROR \"packaging ${app} failed\")
    endif()
  ")
endfunction()

add_subdirectory(cpu_burnout)
