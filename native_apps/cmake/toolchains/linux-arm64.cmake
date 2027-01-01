# Linux arm64 — cross-compile with aarch64-linux-gnu-gcc.
# Install on Debian/Ubuntu:  sudo apt install gcc-aarch64-linux-gnu
# Optional sysroot:          -DNATIVE_SYSROOT=/path/to/target/rootfs
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR aarch64)
set(NATIVE_TARGET_OS linux CACHE STRING "" FORCE)
set(NATIVE_TARGET_ARCH arm64 CACHE STRING "" FORCE)

find_program(AARCH64_GCC aarch64-linux-gnu-gcc)
if(NOT AARCH64_GCC)
  message(FATAL_ERROR
    "aarch64-linux-gnu-gcc not found. Install the cross compiler "
    "(Debian/Ubuntu: sudo apt install gcc-aarch64-linux-gnu) or use "
    "the linux-x86_64 preset. Refusing to build an arm64-labelled "
    "binary with the host compiler.")
endif()
set(CMAKE_C_COMPILER "${AARCH64_GCC}")
add_compile_options(-march=armv8-a)

if(DEFINED NATIVE_SYSROOT AND NATIVE_SYSROOT)
  set(CMAKE_SYSROOT "${NATIVE_SYSROOT}")
  set(CMAKE_FIND_ROOT_PATH "${NATIVE_SYSROOT}")
  set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
  set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
  set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
  set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
endif()
