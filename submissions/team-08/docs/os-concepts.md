# OS mechanisms in the implementation

**server.js · sockets and event delivery**  
The loopback socket carries HTTP requests and a persistent server-sent event connection. The server publishes current state every 200 ms while workers perform blocking operations elsewhere.

**scheduler.js · bounded queues and dispatch**  
A single queue owner prevents two producers from taking the same free slot. FCFS uses arrival order. Priority compares the smallest number first and preserves arrival order for ties. Running jobs retain their worker.

**pool.js · thread lifecycle**  
Each worker is a persistent native thread with its own JavaScript isolate. The parent waits for each exit event before recording a fully stopped pool.

**worker.js · blocking and wake-up**  
A worker announces readiness, then blocks on a shared word. The dispatcher posts a job before setting the word and notifying it. If the notification arrives early, the changed word prevents a lost wake-up.

**jobs.js · workload behavior**  
Counter jobs execute CPU instructions while timed waits block. File operations and subprocess waits can free CPU time for other threads. Job execution times include communication with the scheduler.

**sync.js · atomicity and barriers**  
Compare-and-exchange allows one lock owner. A barrier coordinates arrivals at a common point. In T19, two barriers force both threads to read the same old value before either moves to the next iteration.

**resources.js · accounting**  
The scheduler reserves the requested units before dispatch and releases them on success or failure. An oversized request can never fit and is rejected. T23 enforces a logical limit independent of the host's RSS.

**storage.js · shared files**  
The append lock encloses one complete JSON record. T22 gives each file job a separate descriptor, writes a block, syncs it, then reads and compares the bytes. Readback may use the OS page cache.

**ipc.js and helper.js · process isolation**  
The helper has a different PID and address space. Its standard streams carry the operands and reply. Synchronous spawn inside a worker waits for the child and collects its status, including a controlled exit of 2.

**monitor.js · CPU and memory**  
CPU percentage divides the sum of process user and system time by elapsed time. Multiple active threads can exceed 100%. RSS is the process's resident memory in MiB and includes the runtime.

**trace.js and export.js · timing and persistence**  
The scheduler records event order on a monotonic clock. UTC timestamps aid inspection. A stored attempt references full trial traces, preserving the evidence after live state is reset.

**runner.js · isolation and reproducibility**  
A new worker pool, shared buffer and directory isolate each trial. Explicit gates create reproducible ordering while the assertions check actual completions, timeouts and values.

**experiments.js · deadlock and recovery**  
Opposite lock order can produce circular wait. A timed second acquisition bounds the unsafe case. Always taking A before B eliminates that cycle because no worker can hold B while waiting for A.
