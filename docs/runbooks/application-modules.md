# Applications and module trees

Cases are organized as **Application → Module tree → Case → Content versions**.
An application can represent an operating system, a mobile app, or a website. Its
module tree is shared by Android, iOS, and browser cases. One case targets one
execution platform. Browser tasks execute in isolated Playwright sessions on node slots; see the [browser node guide](browser-node.md).

## Management

- Manage applications and modules in **应用与模块**. Select an application to narrow
  the module tree. Module editing supports a parent selection and numeric order.
- Root and intermediate modules may contain cases. No selected module means
  **未分类**. Sibling names are case-insensitively unique within the application.
- Module moves stay inside their application. Moving under oneself or a descendant
  is rejected. Disabled ancestors cannot receive new children or case assignments.
- The case library and task case picker share the application/module navigation.
  Selecting a module includes descendants by default; the library also supports
  direct-members-only filtering. All text, platform, priority, and status filters
  combine with the tree selection.
- Bulk move operates on the selected page. It is atomic and checks each case's
  organization revision. Moving does not create a content version or change Stable.
- Cross-application moves of cases with historical application-version constraints
  are rejected: those constraints belong to the original product. Create a case in
  the destination application in that situation.
- Delete only empty modules/applications. Historical names remain in JSON snapshots.
  Applicable version/model/chip reference data cannot be deleted while referenced.
- Excel imports select an application and a default platform. A mapped platform
  column can override the default. Module columns accept full paths separated by
  `/`, for example `Account / Sign in / Password`. Modules must already exist.

## Storage and compatibility

Migration `0018_application_tree` adds `cases.app_id`, `cases.module_id`, and
`organization_revision`. Ownership is a container property. `catalog_entries`
modules have a fixed `app_id`, nullable `parent_id`, and `position`.

Existing application modules retain their IDs and become root modules under their
original application. Existing system modules retain their IDs under **待整理应用**;
this is an explicit classification backlog, not an inferred product identity.
Cases take ownership from their latest authored version; cases lacking ownership
also enter **待整理应用**. The migration does not rewrite content JSON, Stable IDs,
case IDs, attempts, or execution snapshots.

New content uses schema version 3 and a unified `target=app` compatibility value.
Legacy schema 1/2 and old catalog creation kinds remain accepted for existing
clients/import integrations. New UI never asks users to choose OS versus App.
The old target field is not the execution platform.

When an attempt receives execution permission, the control plane reads Stable and
captures the then-current application name and module path in the attempt snapshot.
Later renames, moves, and deletions cannot change that snapshot. Editing existing
content uses current ownership; a concurrent move requires refreshing the editor.

## Upgrade

Back up the control-plane PostgreSQL database, deploy the control-plane/node
packages containing the updated contracts together, and run `alembic upgrade head`
from the repository root with the intended `DATABASE_URL`. Deploy the matching web
build. Node packages must understand schema 3 before new cases are executed.

Migration downgrade is deliberately disabled: restore the database backup if rollback
is required. The verification suite applies all migrations to isolated PostgreSQL
schemas and separately tests the transition from schema 0017 with legacy data.
