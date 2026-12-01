# fixtures

Tiny projects the self-test workflow builds. `rust-addon` is a shared library with no dependencies, for `rust-toolchain-cached` and `verified-build-cache`. `ts-project` is two TypeScript files and a tsconfig, for `tsc-incremental`. `ts-solution` is a solution tsconfig with two referenced projects, one of which has a deliberate type error, for the same action. `split-tests` has a test that skips when its build output is missing, for the parallel jobs example. They are not examples to copy.
