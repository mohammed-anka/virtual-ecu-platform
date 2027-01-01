# Linux x86_64 — native build on an amd64 host / Docker ECU image.
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR x86_64)
set(NATIVE_TARGET_OS linux CACHE STRING "" FORCE)
set(NATIVE_TARGET_ARCH x86_64 CACHE STRING "" FORCE)

# Host compiler; override with CC/CXX or -DCMAKE_C_COMPILER=...
if(NOT CMAKE_C_COMPILER)
  set(CMAKE_C_COMPILER cc)
endif()
add_compile_options(-march=x86-64-v2)
