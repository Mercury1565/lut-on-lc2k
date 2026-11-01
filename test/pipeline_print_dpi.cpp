// Verilator builds DPI code with a C++ compiler. pipeline_print.c is plain C
// (used as-is by VCS), so wrap it in C linkage here instead of modifying it.
// Only used by the Verilator flow (see Makefile).
extern "C" {
#include "pipeline_print.c"
}
