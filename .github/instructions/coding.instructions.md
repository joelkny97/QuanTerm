---
applyTo: '**/*.py'
---
Project context and coding guidelines for AI assistants generating code, answering questions, or reviewing changes.

Python/C++ Hybrid Backtesting Development Guidelines

> Status: acceleration today is vectorized NumPy kernels (`quanterm/native/`), not a C++
> extension. A C++/Pybind11 core was explored in phase 6e and found unnecessary (a 1,500-bar
> backtest went 2.66 s → 0.08 s with batch NumPy). The guidance below keeps the code
> "C++-ready" so the core can be revisited if a NumPy path ever becomes the bottleneck; see
> `quanterm/native/README.md` for the conditions to revisit.

1. Core Architectural Philosophy
Performance Separation: Python is for configuration, research, and high-level strategy logic. Hot loops (data iteration, order matching, mathematical loops) are kept vectorized and isolated so they could move to C++ if ever needed.
Memory Management: All data structures must be "C++ friendly." Use contiguous memory (NumPy arrays) rather than Python lists of objects.
Event-Driven Ready: Even in Python, write logic that processes one "bar" or "tick" at a time to ensure easy porting to a C++ event loop later.
2. Design Principles (SOLID)
S (Single Responsibility): Keep the Feeds module strictly for data I/O. Do not mix signal generation with data fetching.
O (Open/Closed): Use Abstract Base Classes (ABCs) for Feeds, Brokers, and Strategies. The engine should be open for extension but closed for modification.
D (Dependency Inversion): The backtesting engine must depend on the BaseFeed interface, not a specific implementation like YahooFeed.
3. Data Pipeline & Interoperability
Vectorized Pre-processing: Use Pandas/NumPy for initial cleaning, but pass data to the engine as NumPy buffers.
Zero-Copy Design: When integrating C++ (via Pybind11), use py::array_t to allow C++ to access Python’s memory directly without copying.
Storage Format: Default to Apache Parquet. It preserves data types and is significantly faster than CSV for the large datasets required by C++ engines.
4. Python Implementation Standards
Type Hinting: All functions must have type hints (ticker: str, data: pd.DataFrame).
Lazy Loading: Feeds should support "lazy loading" or generators to handle datasets that exceed RAM.
Error Handling: Implement custom exceptions (e.g., DataGapError, ExchangeClosedError) to make the engine robust.
5. Preparing for C++ Integration (Pybind11 Hooks)
Minimal State: Keep the state in Python minimal. Pass the state to the C++ extension as a struct or a dictionary that can be parsed into a C++ std::map or object.
Avoid Global Interpreter Lock (GIL): Structure heavy computation so it can run inside a py::gil_scoped_release block in the future.
Standardized Headers: Use consistent OHLCV column naming: ['timestamp', 'open', 'high', 'low', 'close', 'volume'].
6. Testing & Validation
Unit Tests: Use pytest. Every new module must have a corresponding test file in /tests.
Benchmarking: Include a timing decorator to track how long data ingestion and strategy loops take. Set performance "budgets" to identify when it's time to move a module to C++.