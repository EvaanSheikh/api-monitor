\# Research Datasets



This directory contains datasets generated from PulseWatch monitoring

telemetry for research and experimentation.



\## Executions Dataset



`executions.csv` contains completed execution records exported from

the PostgreSQL `executions` table.



The exporter is read-only and does not modify production monitoring

state.



\## Fields



| Field | Description |

|---|---|

| execution\_id | Unique execution identifier |

| monitor\_id | Monitor associated with the execution |

| workspace\_id | Workspace associated with the monitor |

| scheduled\_at | Time at which the execution was scheduled |

| completed\_at | Time at which execution completed |

| status | Execution status |

| status\_code | HTTP response status code |

| response\_time\_ms | HTTP response latency |

| response\_size\_bytes | Response size |

| failure\_code | Failure classification when available |



\## Research Use



The exported telemetry is used for:



1\. Feature engineering

2\. Statistical baselines

3\. ML experiments

4\. Adaptive monitoring experiments

5\. Evaluation of detection latency and monitoring overhead



Production monitoring logic must not depend directly on files in this

directory.

