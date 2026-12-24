---
title: "Azure Log Analytics: evidence"
weight: 1
---

The Log Analytics connector runs KQL hunts against a workspace. The failed
sign-in hunt found no rows in its window, so the run took the no-rows branch and
the query-save step was skipped.

The connector's Configurations tab with the LA capture good configuration
selected.

<!-- step: ev01-01-configuration -->
![log-analytics-01-configuration](log-analytics-01-configuration.png?height=600px)

The Failed Sign-in Hunt run, FINISHED, from the executed logs.

<!-- step: ev01-04-usecase-run -->
![log-analytics-04-usecase-run](log-analytics-04-usecase-run.png?height=600px)

The OUTPUT pane of the Run Hunt step, the response the workspace returned.

<!-- step: ev01-05-step-output -->
![log-analytics-05-step-output](log-analytics-05-step-output.png?height=600px)
