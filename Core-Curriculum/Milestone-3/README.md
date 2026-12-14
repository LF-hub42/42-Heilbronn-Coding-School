
# Milestone 3

## Overview

Milestone 3 focuses on concurrent programming, algorithmic problem solving,
simulation systems and AI-related software development.

## Projects

| Project | Language | Technical Focus |
|---|---|---|
| [Codexion](./Codexion/) | C | Multithreading, synchronization, scheduling |
| [Fly-in](./Fly-in/) | Python | Graph algorithms, drone scheduling, simulation |
| [Call Me Maybe](./Call-Me-Maybe/) | Python | LLM function calling, constrained decoding, structured output |

---

## Codexion

### Description

Codexion is a multithreaded C project from the 42 core curriculum.

It simulates coders sharing a limited set of USB dongles. Each coder needs two
dongles to compile, then continues with debugging and refactoring. The main
focus is coordinating access to shared resources between concurrent threads.

### Technical Choices

- Each coder runs in its own POSIX thread.
- Mutexes and condition variables protect shared state and coordinate dongle access.
- FIFO orders dongle requests by arrival. Earliest Deadline First (EDF) gives
  priority to the earliest burnout deadline.
- A monitor thread detects burnout and checks whether all coders have completed
  the required number of compiles.
- Timestamped event logs are serialized with a mutex.

The project builds with a Makefile using `cc` and `-pthread`.

See the [Codexion project](./Codexion/) for the source code, build instructions,
and technical documentation.

---

## Fly-in

### Description

A Python-based drone simulation project focused on navigating graph-based
environments while managing movement, scheduling and capacity constraints.

### Technical Focus

- Graph algorithms and pathfinding
- Drone scheduling and coordination
- Resource and capacity management
- Simulation and visualization
- Automated testing and benchmarks

See the [Fly-in project](./Fly-in/) for implementation and documentation.

---

## Call Me Maybe

### Description

A Python project focused on LLM function calling and generating structured
function parameters through constrained decoding.

### Technical Focus

- Large Language Model integration
- Constrained decoding
- Schema-based parameter generation
- Structured JSON output
- CLI validation and error handling
- Automated testing and dependency management

See the [Call Me Maybe project](./Call-Me-Maybe/) for implementation and
documentation.
