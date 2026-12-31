# Power BI Design Task Brief

- **Task ID:** {task_id}
- **Category:** {category}
- **Domain:** {domain}
- **Workspace PBIP:** `{pbip_path}`
- **Budget:** wall time <= {wall_seconds} s, cost cap <= ${max_cost_usd:.2f}

## Business Audience

{audience}

## Business Questions to Answer

{business_questions}

## Design Intent and Goals

{design_intent}

## Protected Semantics and Regions (Do Not Break)

{protected_constraints}

## Allowed Modifications

{allowed_modifications}

## Required Pages and Deliverable

- **Required pages:** {required_pages}
- **Expected deliverable:** {expected_deliverable}

## Environment and Capabilities

{capability_block}

## Stop and Integrity Rules

1. Edit only the workspace copy at `{pbip_path}`. Never modify external source directories or publish to a live workspace.
2. Preserve all protected semantics, business metrics, filters, and protected regions unless explicitly authorized above.
3. Validate PBIR structure before finishing and verify your work visually when native rendering is available.
4. Stop cleanly when the deliverable meets the business and design brief, or when resource limits approach.
