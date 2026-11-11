# LUT-Lock demo (`make demo`)

| step | expected | result | as expected |
|---|---|---|---|
| correct key | 36/36 PASS | 36/36 PASS | yes |
| no key (unprogrammed chip) | 0/36 PASS | 0/36 PASS (fails: mem-fault 36) | yes |
| random key 1 (`51c91e7ea419`) | 0/36 PASS | 0/36 PASS (fails: mem-fault 36) | yes |
| random key 2 (`f38b80a4df5a`) | 0/36 PASS | 0/36 PASS (fails: illegal 31, halt-wrong 5) | yes |
| random key 3 (`a5ae8306d03b`) | 0/36 PASS | 0/36 PASS (fails: mem-fault 36) | yes |
| formal check (`make equiv-locked`, both blocks) | equivalent (miter UNSAT) | equivalent (miter UNSAT) | yes |
| SAT attack, ctrl_id, lutlock, 20 LUTs | (measured; cap 600 s) | solved in 0.03 s, 22 DIPs, 20 LUTs / 80 key bits, key equivalent: True | yes |
| SAT attack, ctrl_id, lutlock_wide, 20 LUTs | (measured; cap 600 s) | solved in 0.069 s, 63 DIPs, 20 LUTs / 80 key bits, key equivalent: True | yes |
| SAT attack, ctrl_id, random, 20 LUTs | (measured; cap 600 s) | solved in 0.061 s, 45 DIPs, 20 LUTs / 88 key bits, key equivalent: True | yes |

The SAT attack recovers a working ctrl_id key in well under a second whatever the placement: the block is small and its opcode decoders have 4 inputs each, so its locks fall (Phase 4, `results/attack_summary.md`). Placement matters on large circuits (c6288).
