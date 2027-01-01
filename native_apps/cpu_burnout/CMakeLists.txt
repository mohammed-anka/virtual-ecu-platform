add_executable(cpu_burnout main.c)
target_link_libraries(cpu_burnout PRIVATE native_app_common)
native_app_package(cpu_burnout)
