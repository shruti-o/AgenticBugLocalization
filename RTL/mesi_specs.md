# MESI-Based Multicore Cache System Specification

## 1. System Architecture

- 32-bit, 4-core processor system.
- Each core has a dedicated L1 cache, including separate instruction and data caches.
- All processors share a unified L2 data cache.
- L1 and L2 caches communicate through a common system bus with bus arbitration.

## 2. L1 Cache Organization

- Each L1 data and instruction cache is 256 KB, 4-way set associative, and uses a pseudo-LRU replacement policy.
- Data-level caches implement MESI for coherence; instruction caches do not require a coherence protocol.
- Physically Indexed, Physically Tagged (PIPT); no TLB.
- Write-back and write-allocate; no write buffers.
- Each core has separate L1 instruction and data caches.

## 3. MESI Protocol (L1 Data Cache)

Each cache line can be in one of four states:

- **Modified (M)**
- **Exclusive (E)**
- **Shared (S)**
- **Invalid (I)**

MESI states are updated on both processor-initiated and bus-initiated transactions, including snoop transactions.

### Read Miss

1. If the block is not found and a free line is available, the L1 cache requests bus access (`bus_lv1_lv2_req_proc`).
2. It waits for a grant, asserts `bus_rd` and `lv2_rd`, and places the address on `addr_bus_lv1_lv2`.
3. If no free line is available, the replacement line is selected using pseudo-LRU.

**Replacement handling:**

- If the replaced block is in the **Modified** state, its dirty data must be written back to L2:
  1. Place the address on `addr_bus_lv1_lv2`.
  2. Assert `lv2_wr`.
  3. Wait for `lv2_wr_done`.
  4. Invalidate the MESI state.
- If the replaced block is in the **Shared** or **Exclusive** state, mark it **Invalid**.

### Write Miss

- If a free line is available, follow a similar bus sequence, asserting `bus_rdx` and `lv2_rd` for Exclusive/Modified states.
- On replacement, dirty lines in the **Modified** state must also be written back to L2 using the `lv2_wr` sequence.

### Read Hit / Write Hit

- Data and tags are updated.
- Bus access signals are managed according to the protocol.

### Snoop Side

- On `bus_rd` (bus read) or `bus_rdx` (bus read with intent to modify), other L1 caches update their MESI states accordingly.
- If another cache has the block in the **Modified** state, it supplies the data on the bus and asserts `lv2_wr` to update L2.
- Invalidation logic and the `shared_local`/`invalid` signals propagate state changes.

### Timing

- Bus arbitration uses least-recently-served round robin for processor-side requests.
- Snoop-side requests are granted only if a processor-side grant has occurred.
- All critical signals and transitions are registered to the clock.

## 4. L2 Cache Organization

- Shared, unified data cache: 8 MB, 8-way set associative, using pseudo-LRU.
- No coherence protocol is required at L2; only L1 caches maintain MESI states.
- Handles incoming `lv2_rd` and `lv2_wr` requests and their associated data/address buses.
- Performs memory-side operations (`mem_rd`, `mem_wr`) when required.
- Includes delay handling for arbitration and memory latency.

## 5. Bus and Arbitration

- The arbiter grants bus access using round-robin arbitration for processor requests.
- Snoop requests are serviced only after a processor-side request has been granted, with fixed priority among caches.
- Bus signals include:
  - `bus_lv1_lv2_req_proc`
  - `bus_lv1_lv2_req_snoop`
  - Grant signals
  - Data and address interfaces

## 6. Signal and FSM Interactions

- Each functional block is synchronous to `clk`; all signal and state changes are registered on the clock edge.
- MESI FSMs are implemented in `mesi_fsm_lv1`, with distinct handling for processor and snoop sides.
- Pseudo-LRU state is maintained per set (`lru_var`) and drives the replacement policy.
- The main functional blocks for the data cache (`main_func_lv1_dl`) and their interfaces are outlined with the expected connections for all buses and control signals.
