# QNX arm64 — requires the QNX Software Development Platform (SDP),
# which is licence-gated and NOT part of the free CI stack.
#
# Before configuring, source the SDP environment so that QNX_HOST and
# QNX_TARGET are set, e.g.:
#   source ~/qnx710/qnxsdp-env.sh
#   cmake --preset qnx-arm64
#
# Without the SDP this toolchain fails loudly at configure time
# rather than silently producing a Linux binary labelled as QNX.
set(CMAKE_SYSTEM_NAME QNX)
set(CMAKE_SYSTEM_PROCESSOR aarch64)
set(NATIVE_TARGET_OS qnx CACHE STRING "" FORCE)
set(NATIVE_TARGET_ARCH arm64 CACHE STRING "" FORCE)

if(NOT DEFINED ENV{QNX_HOST} OR NOT DEFINED ENV{QNX_TARGET})
  message(FATAL_ERROR
    "QNX SDP not found: QNX_HOST/QNX_TARGET are not set. Install the "
    "QNX SDP (licence required), source qnxsdp-env.sh, then re-run "
    "`cmake --preset qnx-arm64`. For the free Linux targets use the "
    "linux-x86_64 or linux-arm64 presets instead.")
endif()

set(CMAKE_SYSROOT "$ENV{QNX_TARGET}")
set(CMAKE_FIND_ROOT_PATH "$ENV{QNX_TARGET}")
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)

# QNX compiler driver; -V selects the aarch64le target variant.
set(CMAKE_C_COMPILER "$ENV{QNX_HOST}/usr/bin/qcc")
set(CMAKE_C_COMPILER_TARGET "gcc_ntoaarch64le")
add_compile_options(-Vgcc_ntoaarch64le)
add_link_options(-Vgcc_ntoaarch64le)
