# Built-in AMD GPUs show shared memory use

rhY (2026-12-09, GPU Manager 12.26): the built-in GPU keeps a memory indicator
in Spaced Monitor too — shared memory does not mean the user cannot want to see
whether it is active and how much is used.

A built-in AMD card — behind AMD's "Internal GPP Bridge" (the parent bridge's
lspci name) or on the root PCI bus and not a 3D-controller-only card, GPU
Manager's rule — reports mem_used / mem_total as the reserved VRAM slice plus
the GTT system-RAM pool it borrows, marked shared. The GPU memory card is
titled "Shared · <name>" and reads in MB under 1 GB of use ("38 MB / 47 GB"),
the way GPU Manager shows it; the Hardware page line reads "shared ...".
Discrete AMD cards stay VRAM-only; Intel i915 keeps its own shared pool and
"usage not reported without root" wording. The temperature legend keeps its
"GPU (CPU package)" label only when the reading really is borrowed from the
CPU package.