# 05 — Product copy, philosophy and demo

## Headline (English)

**IAkare Forge — The AI Engineering Control Plane**

**Don't just automate workflows. Engineer AI systems.**

Design with visibility. Review with evidence. Operate with confidence.

## Proposed README introduction (do not overwrite existing README automatically)

Forge is designed around an engineering-first view of AI systems. Instead of reducing a system to a visual workflow, Forge brings its architecture, resources, contracts, policies and operational evidence into a unified engineering workspace.

The visual canvas remains a powerful way to compose and configure systems. The engineering workspace adds complementary perspectives for AI engineers, platform teams and security reviewers.

Our vision is closer to declarative infrastructure and internal developer platforms than traditional workflow automation: a shared understanding of what a system is, what it depends on, which rules apply and what evidence supports its operation.

Bring your own models, tools and infrastructure wherever supported by existing integrations. Forge is intended to complement your stack, not require you to replace it.

## Capability status convention

Public documentation should include a verified capability matrix:

| Capability | Status | Evidence |
|---|---|---|
| Existing canvas | Verify in local repository | Link to actual docs/demo |
| Engineering workspace | Planned until delivered | Link to implementation after verification |
| Declarative configuration view | Planned; scope depends on current config model | Actual supported format |
| Contracts / policy views | Planned; depends on available source | Actual supported contracts/policies |
| Static validation / policy enforcement | Not claimed by this UI expansion | Existing implementation if verified |
| Deployment / evaluation / telemetry views | Planned; depends on connected sources | Actual connected integrations |

Replace template statuses with verified results, not marketing assumptions.

## Philosophy: the gap

Workflow-oriented tools optimize for composition and automation; code-first frameworks optimize for developer flexibility. Forge's product thesis is to make the engineering structure of an AI system a first-class experience across those approaches.

We are inspired by Terraform, Pulumi, CUE and Backstage: declarative configuration, predictable review, explicit resources, reproducibility and platform visibility. These are design principles, not claims that Forge implements their engines or supports their formats today.

Do not publish statements that n8n, Dify or Flowise lack security, tests, versioning, or governance categorically. Do not claim that all code-first frameworks lack contracts or typing. The differentiator must be demonstrated through the Forge experience, not through unverified competitor limitations.

## Terms to prefer

| Prefer | Avoid as primary identity |
|---|---|
| AI system | Workflow |
| Architecture | Flow builder |
| Resource / component | Node (except in the existing canvas) |
| Contract / interface | Input box |
| Evidence / validation report | Green check without evidence |
| Engineering workspace | No-code studio |
| Declared configuration | Infrastructure as Code, unless actually supported |
| Policy visibility | Policy enforcement, unless proven |

## In-product copy

- Overview: `Understand your AI system as a complete engineering asset.`
- Architecture: `Explore the structure, dependencies and declared configuration of your system.`
- Catalog: `Discover the resources and integrations that make up your system.`
- Contracts: `Inspect the interfaces that define how components exchange information.`
- Policies: `Review declared policies, trust boundaries and available enforcement evidence.`
- Validation: `Inspect available engineering checks and identify evidence gaps.`
- Evaluation: `Review measured quality and reliability across available evaluation runs.`
- Observability: `Inspect available operational signals and trace references.`
- Change review: `Understand how recorded system configurations evolve over time.`

## Demo script (90 seconds, after implementation)

0–15s: Start in the new Engineering Overview. Explain the product thesis. Show actual inventory and evidence coverage; omit nonexistent KPIs.

15–30s: Open Architecture. Highlight resources, dependencies and the current declared configuration view. Explicitly say if it is a projection rather than canonical architecture-as-code.

30–45s: Open the existing canvas from Architecture. Demonstrate that visual editing remains unchanged. Return to workspace.

45–65s: Open Contracts and Policies. Show a real schema or an honest unavailable state. Explain the distinction between declared policy and verified enforcement.

65–80s: Open Validation/Evaluation/Observability only if data exists; otherwise show the clearly marked integration gap. Emphasize that evidence is the basis for engineering decisions.

80–90s: Show resource catalog or change review and close: `The canvas is one interface. The AI system is the product.`

If using a demo fixture, show an explicit `Example only` marker throughout the demo. Never mix sample data with real system data.

## Visual hierarchy

The landing material for the new workspace should show Overview, Architecture and evidence tables ahead of canvas screenshots. The canvas stays fully visible as a core capability, but no longer defines the entire narrative. Use existing branding. No automatic rewrite of current homepage or README under the preservation requirement.
