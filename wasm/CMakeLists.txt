# Headless WebAssembly build of the pure C++ MSFA FM synthesis core (Apache-2.0)

set(MSFA_CORE_DIR "${CMAKE_SOURCE_DIR}/app/src/main/jni")

set(MSFA_CORE_SOURCES
  "${MSFA_CORE_DIR}/dx7note.cc"
  "${MSFA_CORE_DIR}/env.cc"
  "${MSFA_CORE_DIR}/exp2.cc"
  "${MSFA_CORE_DIR}/fm_core.cc"
  "${MSFA_CORE_DIR}/fm_op_kernel.cc"
  "${MSFA_CORE_DIR}/freqlut.cc"
  "${MSFA_CORE_DIR}/lfo.cc"
  "${MSFA_CORE_DIR}/log2.cc"
  "${MSFA_CORE_DIR}/patch.cc"
  "${MSFA_CORE_DIR}/pitchenv.cc"
  "${MSFA_CORE_DIR}/sin.cc"
)

add_executable(msfa_headless
  msfa_wasm_abi.cpp
  ${MSFA_CORE_SOURCES}
)

target_include_directories(msfa_headless PRIVATE
  "${MSFA_CORE_DIR}"
)

set(MSFA_WASM_SOURCE_COMMIT "unknown" CACHE STRING
  "Commit of msfa-wasm-headless this module is built from")
set(MSFA_WASM_SOURCE_URL "https://github.com/signalsandsorcery/msfa-wasm-headless" CACHE STRING
  "Public repository holding this module's source")

target_compile_definitions(msfa_headless PRIVATE
  MSFA_WASM_SOURCE_COMMIT="${MSFA_WASM_SOURCE_COMMIT}"
  MSFA_WASM_SOURCE_URL="${MSFA_WASM_SOURCE_URL}"
)

target_compile_options(msfa_headless PRIVATE
  -O3
  -include stddef.h
  -Wno-narrowing
  -Wno-parentheses
)

if(EMSCRIPTEN)
  target_compile_options(msfa_headless PRIVATE
    -msimd128
    -fwasm-exceptions
  )

  set_target_properties(msfa_headless PROPERTIES
    OUTPUT_NAME "msfa_headless"
    SUFFIX ".mjs"
  )

  target_link_options(msfa_headless PRIVATE
    -O3
    -msimd128
    -fwasm-exceptions
    -sINITIAL_MEMORY=16777216
    -sALLOW_MEMORY_GROWTH=0
    -sSTACK_SIZE=1048576
    -sMODULARIZE=1
    -sEXPORT_ES6=1
    -sEXPORT_NAME=createMsfaHeadless
    -sENVIRONMENT=web,webview,worker,worklet,node
    -sNO_EXIT_RUNTIME=1
    -sFILESYSTEM=0
    -sEXPORTED_FUNCTIONS=['_malloc','_free','_wasm_synth_get_block_size','_wasm_synth_create','_wasm_synth_destroy','_wasm_synth_stage_asset','_wasm_synth_refresh_assets','_wasm_synth_set_polyphony','_wasm_synth_load_preset','_wasm_synth_midi_event','_wasm_synth_process_32','_wasm_synth_source_info','_wasm_synth_last_error']
    -sEXPORTED_RUNTIME_METHODS=['HEAPF32','HEAPU8','stringToUTF8','lengthBytesUTF8','UTF8ToString']
  )

  configure_file(
    "${CMAKE_CURRENT_SOURCE_DIR}/msfa_headless.worklet.mjs"
    "${CMAKE_CURRENT_BINARY_DIR}/msfa_headless.worklet.mjs"
    COPYONLY
  )
endif()
