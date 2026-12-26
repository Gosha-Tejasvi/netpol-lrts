"""lrts: learning-assisted, change-aware test selection for Kubernetes NetworkPolicy updates.

Pipeline:  mine real policy changes -> synthesize runnable clusters -> label probes on real CNIs
           -> extract features -> train/evaluate risk-ranking models.
The exact C1 selection from `netpolrts` is kept as the safety backbone; ML only ranks the extra probes.
"""
