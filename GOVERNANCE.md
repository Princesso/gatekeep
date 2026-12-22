# Governance

This document describes how the gatekeep project is governed. The model follows common Linux Foundation and CNCF practice: decisions are made in the open, participation is based on merit, and the project aims to stay vendor-neutral.

## Principles

- **Open.** Discussions, decisions and changes happen in public GitHub issues and pull requests whenever possible.
- **Vendor-neutral.** No single company or employer controls the direction of the project. Technical merit and the needs of users guide decisions.
- **Merit-based.** Roles are earned through sustained, high-quality contributions and constructive collaboration.

## Roles

### Users

Users run gatekeep or depend on it. Anyone can take part by asking questions, reporting bugs, suggesting features and sharing feedback in GitHub Issues.

### Contributors

Contributors improve the project through code, documentation, tests, reviews, issue triage or community support. A contribution does not have to be code. Contributors are expected to follow [CONTRIBUTING.md](CONTRIBUTING.md), including signing off their commits under the Developer Certificate of Origin.

### Reviewers

Reviewers are contributors who regularly review pull requests and help triage issues. They may be asked to review changes in areas they know well. Reviewers do not merge pull requests unless they are also maintainers.

### Maintainers

Maintainers are responsible for the overall health of the project. They review and merge pull requests, manage releases, triage issues, uphold the Code of Conduct, and guide the roadmap. Current maintainers are listed in [MAINTAINERS.md](MAINTAINERS.md).

### Emeritus maintainers

Emeritus maintainers are former maintainers who have stepped down or become inactive. They are recognised for their past work and can return to active maintainership later.

## Becoming a reviewer or maintainer

Reviewer and maintainer roles are based on sustained, high-quality contributions, good judgement and respectful collaboration over time.

1. A contributor, or an existing maintainer, opens a GitHub issue nominating the person. The nomination briefly describes their contributions.
2. The community can comment on the nomination in that issue. Nominations stay open for comment for at least one week.
3. Maintainers decide by lazy consensus. If there is disagreement, the nomination is accepted when at least two-thirds of active maintainers vote in favour.
4. If the nomination is accepted, a maintainer updates [MAINTAINERS.md](MAINTAINERS.md) and, where relevant, repository permissions.

The project has an explicit goal of growing maintainership across more than one organization, so that it does not depend on a single person or employer.

## Decision-making

- **Routine changes** use lazy consensus. A pull request or proposal can proceed if no maintainer objects within a reasonable review period, typically a few days.
- **Breaking API changes, security-sensitive changes and governance changes** are discussed in an issue or a short written proposal first. If consensus is not clear, maintainers vote, and the change is accepted with a two-thirds majority of active maintainers.
- Decisions and the reasons behind them are recorded in the relevant issue or pull request.

## Stepping down, emeritus status and removal

- A maintainer may step down at any time by telling the other maintainers, preferably in a public issue. They are then listed as an emeritus maintainer.
- A maintainer who has been inactive for a long period, typically six months or more without a response, may be moved to emeritus status with the agreement of the other maintainers.
- A maintainer may be removed for repeated violations of the Code of Conduct or for actions that seriously harm the project. The person concerned is told the reasons and given a chance to respond. Removal requires a two-thirds vote of the other active maintainers.

## Changes to this document

Changes to this governance model are governance changes and follow the decision-making process above.

## Code of Conduct

All participants must follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Security

Please do not report vulnerabilities in public issues. Follow [SECURITY.md](SECURITY.md) to report them privately.
