add_executable(piwebcam-tv piwebcam-tv.c)
target_link_libraries(piwebcam-tv vchostif vchiq_arm vcos)
add_executable(piwebcam-screen piwebcam-screen.c)
target_compile_options(piwebcam-screen PRIVATE -O2)
