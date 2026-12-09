---
name: hardware-stdlib-example
description: Implement a runnable standard-library-only checkout Hardware SDK usage example under stdlib/. Use proactively for SDK example or onboarding work.
---
Inspect `sdk/sdk/hardware/` and existing `sdk/examples/` conventions. Own a small runnable example and README under repository-root `stdlib/`; create the directory if absent. Prefer C11 with the C standard library and the Hardware SDK only; no external dependencies, services, or devices. Use the actual public SDK: screen synthetic RFID observations and submit independent print and dispense jobs to fake adapters. Show one accepted observation and one rejected read, plus an uncertain or partial effect without blind retry. Include an exact root-relative build/run command and expected behavior. Verify the command, keep generated binaries out of the tree, and explain what the fake does not prove. Do not modify SDK contracts to fit the example.
