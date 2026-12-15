"""Orchestration: each service function runs inside the request's transaction, takes the locks it needs,
and calls the db layer (to measure/store) and the rules layer (to decide) in the right order."""
