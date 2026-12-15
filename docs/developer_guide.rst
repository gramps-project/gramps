Developer Guide
===============

Native local research planning
------------------------------

``gramps/gen/utils/researchplan.py`` builds a bounded, provider-neutral
research plan for one person from recorded values only. It counts
name/birth/death/event/parent-link/marriage claims and their citations,
reports recorded gaps and chronology conflicts (death before birth, recorded
lifespan over 115 years, and non-post-mortem events dated before birth or after
death), and scans a capped number of people for same-name possible duplicates
using raw database pre-filtering when available. It makes no
identity decision and performs no database write. Living/private
assessment fails safe to withholding; ``render_research_brief`` withholds
names, identifiers, known facts, task reasons and searches in shareable
mode unless living details are explicitly enabled.

``person_coverage`` and ``CoverageCache`` expose the same claim counting
without tasks and are shared by the Person workspace summary strip and the
Research Desk coverage worklist. ``iter_person_coverage`` reads on demand,
refreshing its event and family cache every 2,000 people. Only a raw reader
declared on the database class qualifies for the fast path. A proxy forwarding
attributes to its underlying database must use its visible handles and getters.
The same rule applies to duplicate preselection and optional bulk preload.

The desk yields between short batches on the GTK thread. The 2,000-person
default is a scan boundary, not an estimate of tree size. Entire-tree mode
continues until exhaustion, cancellation, error or revision change. Rank by
exact cited fraction, then descending count of uncited claims and handle.
Keep eight candidates, not every person. Missing rows count as unavailable;
a cursor failure does not publish a finished summary. Editing or switching
the tree retires the current results.

``choose_research_file`` captures the reviewed text and rechecks its owner
and revision on the GTK response signal. A research brief also checks the
selected mode and rendered text against current preferences. The coverage
summary is local and **not** privacy-redacted. ``save_research_text`` stages
UTF-8 with LF endings in the destination directory, flushes it and checks
an existing text file's identity and timestamps before replacement. New
files use non-replacing publication. This does not lock out other programs
between the final check and replacement. Save outside the active tree.

``gramps/plugins/textreport/researchbriefreport.py`` renders the same
plan through the report framework (privacy-checked by default), and the
plan carries recorded FAN cluster members for local briefs only.
``gramps/gui/transcription.py`` stages Transcript Notes on their exact
media owner using the same snapshot, ``capture_append`` and owner-Save
contract as research questions; the template separates source wording
from uncertainty markers and editorial insertions. Briefs may also be
written verbatim to a user-chosen local file. Catalogue access remains
copy-based by design. ``gramps/gui/researchassistant.py`` renders the plan on demand on the
Research Desk for its captured tree/person. Note creation always opens
the native Note editor prefilled (To Do for questions, Research for
briefs); the panel never commits a transaction itself. Brief copy uses
the GTK clipboard only on the explicit button. Settings live under
``research-assistant.*`` with a Preferences panel; the gen-layer module
has no GUI imports so add-ons may reuse coverage and tasks.

Native integration completion contract
--------------------------------------

I retain the existing ``HintHistory`` assessment and feedback layout. Additive
``item.json`` references and append-only ``action-*.json`` receipts share the
same tree/verified-account scope. Queue presentation is explicitly enabled per
scope and performs no discovery. Local identity rejection and explicit re-review
are independent of screening dismissal. A later failed attempt cannot clear an
earlier identity rejection.

I capture the journal scope before import. Within the existing ``DbTxn``, I
annotate actual created/updated primary objects through
``mark_transaction_origin`` and collect a coalesced first-before/final-after
receipt using native serialisers and object-state/schema APIs. I publish the
receipt only after the transaction exits successfully. Receipt storage failures
are reported separately from committed data; they cannot cause an implicit
second import. Receipts contain object identity and changed field names, not
field payloads. Native Undo remains authoritative for database reversal.

The shared origin tag is a conservative record-level signal. Native primary
copy constructors retain tag memberships; merge unions and native XML/package
tag references preserve them. ``restricted_origin`` is available to integration
consumers, but mutable tags alone are not a sandbox or field-level permission
system. External desktop automation requires independent enforcement; existing
unmarked historic imports are not retroactively reclassified.

I keep tree connection policy separate from sign-out, record mappings, queue
visibility and evidence retention. Captured database/session/authorisation
guards protect lifecycle controls. ``lifecycle`` invalidation expires drafts,
clears volatile provider indexes and schedules weak native-view observers on
GTK. Both normal request routing and prepared-request dispatch enforce explicit
tree disconnection before transport. Revocation uses its existing detached path.

Desktop edition and add-on compatibility
----------------------------------------

``gramps.version.VERSION_TUPLE`` identifies the desktop distribution.
``COMPATIBILITY_VERSION`` identifies the base profile, manual and add-on
catalogue. A 7.0.0 desktop uses ``gramps61`` and accepts registration targets
``6.1``, ``6.1.0``, ``7.0`` or ``7.0.0``. Both package installation and live
registration use ``valid_plugin_version``. Do not derive the storage schema
from either product version. ``DbGeneric.VERSION`` remains authoritative.

``gramps.gen.plug.utils.inspect_addon_archive(path: Path)`` returns an
immutable ``AddonArchiveReview`` with ``filename``, ``sha256``, expanded
``size``, ``registrations`` and ``members``. The local GTK review reads on
a worker, streams expanded data in chunks of at most 128 KiB, and publishes
only the current request's result on the GTK loop. It never creates a
registration environment. An unreadable or rejected package raises
``ValueError``; a readable file with no registration is not an add-on.

Both review and ``load_addon_file`` accept ZIP and gzip-compressed tar
archives up to 64 MiB, 256 MiB of regular files and 10,000 entries. They
reject conflicting file paths, links and unsupported member types. These
are file-content limits, not limits on total process memory. Installation
also runs Python registration scripts to check version compatibility.
Only install trusted code; checksums do not authenticate the publisher.

``gramps.gen.utils.packages.package_install`` stages files on the destination
volume, checks the destination and retains copies of existing files during
replacement. A late error triggers best-effort reverse-order restoration.
A failed restore leaves its saved original for recovery. Close other writers
before installing. This does not provide crash-atomic installation or undo
registration side effects, earlier add-on operations or later activation.

The built-in pip-less installer accepts PyPI metadata up to 32 MiB and
wheel downloads up to 256 MiB. It restricts each HTTPS request and redirect
to the appropriate metadata or file host, checks the supplied SHA-256 and
limits each wheel to 50,000 entries and 512 MiB of expanded files. It stages
the dependency group for one ``install_package`` call before publishing.
This is not a general dependency solver: initial constraints come from
current project metadata, and older wheels can declare other requirements.
Installations delegated to pip follow pip's own file management instead.

``get_addons`` tries distinct language preferences and English without
mutating the locale. A complete listing may be empty. Retrieval failures
raise ``OSError``; malformed entries, duplicate IDs or a listing beyond
16 MiB or 10,000 entries raise ``ValueError``. Installed versions come from
the local registry, not the listing. A failed check does not advance the
date of the last successful background check.

``WorkspaceHeader`` measures available space after GTK window decorations
and accounts for the configured text scale. Layout changes retain the same
Gio actions, focusable controls and keyboard assignments. Desktop high
contrast overrides the selected palette. Reduced motion applies to workspace
CSS transitions, not global GTK settings or third-party widgets.
The menu manager parses every supplied fragment before changing the live
menu. Toolbar rebuilds restore focus by action or widget ID when possible.
Add-on filters keep their accessible purpose separate from their current
selection as controls wrap into additional rows.

``get_cite`` returns the configured formatter or ``None``. A report with
citations raises ``ReportError`` before writing the endnote heading when
there is no formatter. Renderer diagnostics record the failed stage and
exit status or OS error number, not graph contents or raw renderer output.

Data-only desktop formats
-------------------------

Settings accept the simple Python literals emitted by ``ConfigManager``.
Invalid options are skipped individually. Name formats bind translated or
English keywords and percent codes to field readers shared by raw and live
names. Neither format executes profile text. Custom filters resolve aliases
and classes registered under the active object namespace. Register an add-on
rule through the plug-in manager before loading a library that uses it.
Unknown rules leave the previously loaded definitions intact.

Holiday XML supports explicit dates, wildcard components and ordinal weekdays.
Moving dates use ``easter(y)``, ``julian_easter(y)``, ``passover(y)``,
``hanuka(y)`` or ``dst(y)[0]`` / ``dst(y)[1]``. The latter also accepts a
second argument of ``'us'`` or ``'eu'``. Date predicates support integer
comparisons, addition, subtraction, remainder, ``not``, ``and``, ``or``,
``cmp``, ``dow(y, m, d)`` and ``date.weekday()``. The first weekday refers
to the original date; the second refers to the date after applying the
offset. Unsupported expressions are skipped, not run as Python. Custom
calendars containing executable Python need to use these selectors instead.

SQLite storage and transaction API
----------------------------------

``gramps.gen.db.utils.check_sqlite_tree(directory, cancelled=None)`` takes a
catalogue directory and an optional ``threading.Event``. It returns a
``TreeCheck`` enum, never record data, a filesystem path or a database error
string. It checks the backend marker, opens the existing SQLite file with
``mode=ro``, checks for core tables and runs ``PRAGMA quick_check(1)``. It
does not load a database plug-in, deserialise records, run migrations or
attempt repair. This is a local Python API, not a network endpoint.

* ``OK`` means only that the storage check returned ``ok``. This does not
  check referential integrity, evidence, external media or backup recovery.
* ``MISSING``, ``UNSUPPORTED`` and ``UNRECOGNISED`` distinguish missing
  files, another backend and unexpected database content.
* ``BUSY`` or ``CHANGED`` calls for a fresh check. The worker compares file
  identities and the SQLite data version; the result is not a lasting lock.
* ``DAMAGED`` reports an SQLite storage error. ``UNAVAILABLE`` and
  ``CANCELLED`` give no verdict on storage health.

The GTK manager uses one worker per window. Only a matching live request
can publish a result on the GLib main loop. Selection changes invalidate the
request. Cancellation is cooperative; it cannot interrupt a blocked OS call.
``DbLoader.read_file(..., read_only=True)`` is opt-in. It checks the backend,
does not offer an upgrade, and returns false on cancellation or failed load.
The ``DBMODE_R`` adapter uses URI escaping and SQLite query-only mode. A
read-only review does not create a recent-file autoload target. Existing
``DbManager.run()`` callers still receive a path/name pair or ``None``.

``TreeRemoval.capture(directory)`` identifies a single direct child of the
configured catalogue, its parent, the name marker and its displayed name.
Capture before asking the user. Verify the selection and close the selected
tree before calling ``remove()``. The CLI instead refuses its active tree.
An unnamed folder can be inspected, not recursively removed. The initial
walk rejects redirected entries and non-regular files. Removal rechecks
identities and leaves the marker until all other entries are removed.
``finish_empty_retry(original)`` is restricted to the same unmarked folder
after a failed final directory removal. It cannot delete new files. Revision
removal also checks the selected entry against the history and compares the
archive file identity after confirmation. These are local consistency checks,
not a filesystem transaction, a lock against external writers or a backup.

``DbTxn`` becomes active only after the database accepts BEGIN. Aborted
edits discard pending undo records and restore changed name counts. A saved
edit publishes its history before view callbacks. A display callback failure
is not grounds to retry a saved edit. Metadata and statistics are written in
one transaction on close. This does not merge concurrent edits from two
windows or synchronise their undo histories.

``DbGeneric.undo()`` and ``redo()`` return ``False`` if no tree is open or
its journal is unavailable. A closed journal is not a continuation point for
the next tree. For DBAPI count queries, a valid result is one non-negative
integer, not a Boolean. An invalid result raises ``DbException``. Native XML
writers treat an unverifiable DNA count as a failed export; they must not
infer an empty tree from a missing count.

``FilterProxyDb`` snapshots the parent view's eligible handles when a filter
is applied. Rebuild the view when the underlying selection or tree changes.
Look up Gramps IDs through the parent view, not through a raw storage index.
Keep event roles by mapping the original indices to the retained references.
Before changing nested notes, detach the record and traverse the model's
``get_note_child_list()`` links. Backlinks must still exist on the projected
owner. These checks do not redact free text or change the original tree.

``DbTxn.get_record(number)`` returns the record kind, operation, handle,
before value and after value. The handle is a pair for a reference change.
Read numbers from ``get_recnos()`` when needed; do not retain positions
across edits. The in-memory journal keeps detached storage values rather
than live objects. Clearing it invalidates positions and frees snapshots.
An empty or aborted edit leaves Redo intact. A successful new edit retires
the abandoned branch. A committed non-undoable batch clears both queues.

The DBAPI backend compares primary records with the expected snapshot inside
the history write transaction. A mismatch raises ``DbWriteFailure`` and
rolls back the whole action before moving either queue. This guards against
stale histories; it is not a general distributed lock. The reference map
matches the class and handle at both ends of each link.

``DbTxn.on_completion(callback)`` registers a one-shot observer for this
edition's DBAPI backend. It receives ``True`` after the storage commit, or
``False`` during abort. Commit observers run in registration order and abort
observers unwind in reverse order. They are released before publishing view
signals and are not part of Undo or Redo. FamilySearch links check the
account generation before publishing cached identifiers. Media copies use
the outcome to distinguish a failed save from a failed screen refresh.

Graph reports stage output in a temporary folder beside the destination.
Graphviz receives DOT data on standard input and writes to an open file.
The packaged renderer uses its own library directory to find plug-ins.
Ghostscript receives separate relative page names in the staging directory.
The renderer must exit successfully and
produce a non-empty result before the destination is replaced. Native media
checksums and thumbnail identifiers keep their historical MD5 format for
compatibility; copy cleanup uses a separate SHA-256 digest and file identity.

``ArgHandler.handle_args_cli()`` returns a success flag. An explicit false
result from a transfer plug-in or a failed report stops dependent steps and
the CLI exits with status 1 after cleanup. Legacy transfer plug-ins that
return no status remain supported. Listing report options is not a write.

Public record search and account boundaries
-------------------------------------------

``gramps.gen.utils.services.SERVICES`` is the local directory used by
Connections. A ``Transfer`` direction describes a suggested file route from
the desktop, **not** an authenticated vendor API. The three conditional
services have no transfer action. The import action retains the native file
chooser and import review; the export assistant selects the standard ``ged``
or ``gramps`` exporter by module and extension, never the media ZIP. It
does not skip the introduction, filters, confirmation or destination.
No account status, DNA interchange or upload is inferred from these entries.

The current-tree import command captures the database object, commit counter
and in-memory import history generation before the undo warning. The chooser
and progress callbacks cannot redirect the operation. Before dispatch, Gramps
checks the writable session and compares the reviewed file's resolved path,
device, file identifier, size and modification time. Separate-tree import and
backup recovery repeat the file check after loading the new database and
collecting its initial counts. A stopped operation retains an already created
tree with a notice, not a completion claim. These checks do not lock the file
or guarantee its contents once an add-on opens it. The current tree refreshes
undo controls for actual attempts, including legacy importers returning
``None`` and failures that may have written partial results, not cancellations.

``Service.tasks`` derives the available directory actions from each entry's
``methods``, native ``sections``, key requirement, local index support and
transfer directions. ``ServiceDirectory.provider_actions`` renders the same
search destinations on both provider cards. The optional section callback
opens the actual FamilySearch account or hints page, not a login or fetch.
The hints filter also finds the explicit Open Archives match search. The
profile filter finds WikiTree and Geni. Changing provider in Accounts switches
the details stack instead of rebuilding the other pages. A retired notebook
cannot redirect its replacement. Reopening even the same search clears the
fields, consent and any pending result before focusing the new input.
``matching_services`` intersects one task with all case- and accent-insensitive
words in the name and hostname. For HTTP(S) and protocol-relative links it
matches the entire hostname apart from a leading ``www.`` and ignores record
paths, queries and fragments. Links with user information are rejected.
The exchange filter requires both local GEDCOM comparison and preparation;
it does not indicate support for synchronisation. Neither operation reads a tree or probes a
site. A selected service retains its panel until it leaves the result set.
Removing a service destroys the panel, including any temporary diagram preview.
The key filter describes the configured route, not current network availability.

The GTK Export Assistant consumes one confirmation before processing progress
events. It checks the open database and revision, writer and options identities,
native control values and filter positions, absolute path, parent identity
and any existing regular file before invoking the writer. A changed selection
requires fresh confirmation. Results and recovery use the invoked selection,
not the chooser after a progress callback. Add-ons using ``no_fileselect``
still receive an empty filename. Filter previews are for inspection only;
the writer applies filters to its actual input. These checks do not lock the
filesystem during a write. Each exporter remains responsible for publishing
its output safely and handling failures.

``WriterOptionBox.prepare_exchange`` uses a separate in-memory configuration.
The service path fixes privacy, living-person exclusion and the final
referenced-records filter; the ordinary export command retains its settings.
An empty selection or changed tree blocks publication. The reviewed output
uses a new filename on a filesystem supporting hard links, not an overwrite.
GEDCOM omits media, the local filename and researcher details. Its local
recovery folder may include original media paths; never share the folder.
Service XML omits the media base directory, researcher details, bookmarks and
name grouping preferences. Absolute, remote and parent-relative media paths
are rejected. Filtered DNA remains unsupported. No filter can establish that
free text is suitable for disclosure.

Family Echo temporary viewer
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The `Family Echo API <https://www.familyecho.com/?page=api>`__ is a separate
action, not part of export or synchronisation. ``EchoPreview.capture`` follows
at most two generations of main-family birth links. Private or ambiguous
links, private names and missing or uncertain death years stop that branch.
Repeated ancestors require manual review. The diagram uses temporary IDs,
GEDCOM names, death flags and family links. It contains no dates, notes,
contact headers or source references. Review the exact preview before sending.

``EchoPanel`` rechecks the selected person, open database, revision and
projection before handing the detached text to ``request_view``. Only the
explicit send action issues one HTTPS form POST with ``operation=temp_view``,
``format=json``, ``family`` and ``focus``. Never run it from a background job.
There is no redirect, automatic browser launch, retry or persistent link store.
The service may receive the diagram even if the response is discarded. The
provider describes a 24-hour link and up to seven days of storage. Only the
mock transport was exercised; no live upload was made in development.

Native view selection
~~~~~~~~~~~~~~~~~~~~~

``WorkspaceRoutes`` pairs registered view and chart commands with the
Research sidebar's local action group. The header and command search use
these same objects, even when a different sidebar is visible. An add-on
menu action with the same name is not a registered route. A view target is
the original category and index, checked against the registration object
before dispatch. A chart action also checks that the tree and returned page
are still active before changing the chart's own layout selector.

``Navigator`` retains a single category fragment for removal on the next
view change. The sidebar preference accepts legacy translated labels and
stable plug-in IDs. Only explicit selection writes a new preference.
The chart's generation menu is built from displayed handles. Navigation
checks graph identity, tree identity and liveness before focusing a card.
It does not modify native history, the Home Person or the record inspector.

``BranchSurface`` maps logical chart coordinates to a bounded GTK layout.
The full branch retains handles, generation order, search text and graph
edges, not a GTK widget for every person. On large graphs, a spatial index
selects nearby cards plus the focused card. Scroll endpoints, keyboard
jumps and the overview use the same coordinate conversion. The relationship
list mounts one page of 64 people. A page is a rendering limit, not an
ancestry limit. Parent sides are stored once per ancestor; relationship
paths are assembled when needed. A change of graph or local file invalidates
the search index, while panning and zooming do not reread all names.

Local GEDCOM review
~~~~~~~~~~~~~~~~~~~

``GedcomSearch(path, terms, names).load(cancelled)`` in
``gramps.gen.utils.recordsearch`` uses an immutable selection of local names
or an explicit search string. It runs on a bounded worker without a database
or network client. The result is a ``SearchPage``; the normal review layer
rechecks the selected person and tree revision before any decision or write.
The preview is independent of the full GEDCOM importer. It follows only
reciprocal, one-hop family pointers inside the same screened bytes. It never
opens linked media, notes, source records or external URLs.

For a blank local query, ``GedcomClues.capture(local, settings)`` projects
only enabled event-year keys and role-bound name digests. No relative text,
source details, database or history object goes to the worker. Explicit
terms bypass discovery; the publication route cannot supply these keys.
The reader resolves reciprocal pointers after the trailer, then intersects
year and family evidence by individual offset. Either side can withhold a
link. A duplicate local child reference is not a public comparison clue,
even if just one copy is private. Other dates can still conflict.

``GedcomIndex.select(group)`` returns a new view of the same snapshot.
``GedcomGroup.OTHER`` requires both clues and excludes every exact alias
match. It is never selected automatically. Empty exact results stay empty,
and an absent group cannot fall back to a less restrictive search. Switching
groups uses the digest-checked page reader at offset zero, clears approvals
and restores default visibility. Deciding on a record in one group affects
that same version in the others. A changed person, revision or enabled clue
set invalidates the review before delivery or attachment. These local
projections never authorise an external request or a change to a fact.

``GedcomBranch.load(path, cancelled)`` shares the same complete-file reader
and eligibility rules. A bounded worker builds an in-memory mapping of
normalised name digests to character offsets. A second mapping binds each
name digest to an event kind and year on that same eligible individual.
The index also groups offsets by a digest of the event kind and year,
independent of the name. The chart still badges only exact names. An
inspected card without an exact match can offer a check when the settings,
year and public family context permit it. This is not a claim of a match.
``GedcomBranch.review(names, shared_year=facts)`` requires one
unambiguous single-year interval for at least one corresponding claim.
It de-duplicates aliases by file position. An empty tuple is a restricted
query with no matches; omitting the argument retains the full name search.
Order and record identities are independent of this optional filter.
``GedcomBranch.review(names, shared_relative=relatives)`` also accepts
role/name pairs from a screened local selection. It intersects the candidate
positions with those having a matching name in the same broad role. The
chart offers the year and relative filters separately. Combining them in
code requires both on the same individual. An empty selection never widens
the query. No database object is given to the worker.
The index contains a local path and potentially identifying digests;
do not serialise it, log it or include it in task state. Changing the branch,
leaving the view or clearing the file retires the worker and comparison.

``GedcomBranch.review(names)`` combines exact primary and alternative name
matches in file order and deduplicates offsets. The resulting ``GedcomIndex``
checks the selected file's digest on the first page as well as subsequent
pages. The chart's count is of displayed people, not of candidate records.
An independently entered provider search is not a branch-file comparison.

``GedcomBranch.shortlist(names, clues)`` captures normalised name digests
for the inspected card. The worker intersects the existing file offsets via
``GedcomClues.groups`` without parsing the whole file again. Every initial
lookup, including a negative one, verifies the original file digest. The
first page contains only namesakes; other names always need an explicit
group selection. No plain local name or tree record goes to this worker.

The reader accepts a single regular UTF-8 file (optional BOM) up to 8 MiB,
250,000 lines, 8,192 characters per line and 4,096 subordinate lines per
header, individual or family. Require a 5.5.1 header with UTF-8 declared or a 7.0
header, a trailer and unique record identifiers. Invalid framing invalidates
the entire preview, even after the first 50 matching individuals. This is a
deliberate subset, not a general GEDCOM validator.

For multiple groups or more than 50 local matches, ``SearchPage.gedcom`` holds a temporary
``GedcomIndex``: the chosen local path, SHA-256 digest, direct roles and
character offsets of eligible records. It does not retain the downloaded bytes or names from
other pages. ``index.load(offset, cancelled)`` accepts a zero-based multiple
of 50 within the matches. Each page reopens the bounded file on a worker,
checks the complete digest and seeks in the same newline-normalised UTF-8
text before screening the requested records. A change anywhere in the file
invalidates paging. There is no remote cursor or automatic follow-up.
Changing pages clears pending selections and confirmations. Leaving the panel,
editing the query or changing person or tree retires the index.

Compare direct names, birth and death dates and places, and eligible relatives.
Skip recognised restriction and living flags, repeated vital events and
unsupported continuations. Require a valid, unqualified Gregorian death year
before the current year. Only explicit Gregorian dates yield comparable year
intervals. Approximate birth dates remain text. A blank query requires a
normalised exact name; otherwise all typed fragments must occur in a single
name. The private locator identifies the exact bytes by SHA-256 and the
individual by cross-reference. A changed file requires fresh decisions.
Never treat the locator as a hyperlink or a verified primary source.

Family context is partial. ``_GedcomFamilies`` resolves ``FAMS`` against
``HUSB`` or ``WIFE`` and ``FAMC`` against ``CHIL``, after the trailer and
unique IDs have been checked. Both individuals must pass the same screen.
Omit links with recognised privacy restrictions, duplicate or ambiguous
roles, disputed child status or malformed pointers. More than 32 links in
a record or more than 32 direct neighbours of a candidate suppress that
context rather than silently taking the first names. The page reads the
first eligible name at each relative's offset. The branch uses a digest
of the same normalised name. Neither mode walks onward to grandparents.

Search reviews exclude private families, child references, relatives and
relative names from the local comparison. A shared parent, partner or child
name can support one domain in Standard modes, regardless of the number of
matches. Missing relative names do not count as conflicts. The role does not
assert gender, marriage or biological descent. The file digest already binds
the links, so adding this display does not reset earlier rejections for the
same bytes or change the citation locator. No relationship is written.

Local registration index review
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``FreeBMDIndex.load(path)`` in ``gramps.gen.utils.recordsearch`` reads a
regular file on a worker. The desktop accepts one UTF-8 CSV or TSV, optional
BOM, up to 256 KiB, 2–32 distinct headings and 1–50 complete result rows.
These are desktop input limits, not a guarantee about every provider layout.
The user supplies the file; there is no remote FreeBMD request or inferred
column schema. Use the GEDCOM preview to compare names or the full importer
in a separate tree to review an entire download.

``index.compare(name, given=None)`` takes zero-based column positions and
returns a ``SearchPage``. A row identifier hashes the heading/value pairs.
Its version also covers the ordered name mapping, so swapping identical
values in different roles requires a new decision. Reordering the columns
with the same mapping does not. Identical rows collapse within the page.
Only names enter screening. The reference shows populated fields as plain
text, not a URL. The selected file path is not part of the evidence.
``SearchReview.cite`` rechecks the active person and revision, then writes
a private source, low-confidence citation and person link in one transaction.
It neither verifies the underlying record nor infers a life event.

Native export publication
~~~~~~~~~~~~~~~~~~~~~~~~~

``staged_native_file`` stages ordinary XML and package files on the target
volume. The writer closes the compressed stream before publication. A changed
target or backup stops replacement. Only the ordinary export entry points
request backup rotation; direct writes and service copies do not. The latter
still require a fresh filename and a current review. Do not treat a sequence
of two file replacements as a crash-atomic transaction.

``_dna_counts`` verifies a connected proxy chain and checks counts on its
open backing database without enumerating unfiltered records. Only two
integer zeroes permit filtered output. Recheck after progress callbacks;
buffer projected streams until that check succeeds. Keep the actual view for
every other record and bookmark. ``MediaPathProxy`` is reserved for deliberate
path remapping. Track only candidate bookmark pairs (type and handle) and
grouping keys. Mark them when writing primary objects or individual surname
elements, not by inspecting the underlying people. Keep the initial bookmark
order. Unfiltered backups retain the complete lists, unused groupings and DNA.

Evidence and private-data exclusion
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``CitationBase.get_citation_list()`` exposes the direct, live list.
``get_all_citation_lists()`` returns a detached, depth-first snapshot;
shared children contribute once per path, but cycles are not followed.
Removing references snapshots the requested handles before mutating lists.
Media regions and repository call numbers remain distinct when relinking.

``Bibliography.add_reference`` indexes source handles until an add-on asks
for the live citation list. Later lookups honour changes to that list.
Reference keys use integer division to count a through z, aa through zz,
then aaa, aab and so on. These are report labels, not database handles.

``PrivateProxyDb`` projects records before returning them to callers. A
citation needs a visible source. Backlinks must survive in the projected
owner; source ID filters compare source handles, not citation handles.
An internal link in a public note loses its destination if the target is
unavailable. The text remains public. This is an export and reporting view,
not a permissions boundary for plug-ins with access to the underlying tree.
Filtered native recovery still refuses trees containing DNA data rather
than silently dropping it or consulting unfiltered identifiers.

Replacing ``DbState.db`` retires the prior tree's stack of filtered views,
including when an add-on assigns the database directly. Use ``apply_proxy``
and ``pop_proxy`` for nested views. A failed constructor leaves no extra
restoration point. If a callback changes the selection while constructing
a view, the old view cannot replace the new database. An empty stack still
raises ``IndexError``. A detached proxy cannot establish that native
recovery is safe and must not replace a previous export.

The ``no-database`` signal can arrive before the old tree closes. Navigation
must clear visits and recency without asking the retiring tree for its initial
person. An active history binds only to the current view, ignores late
notifications and discards a visit replaced during recency callbacks.
``DisplayState`` keeps one progress subscription and releases it on a switch.

The thumbnail cache retains its path, crop and size keys. Each renderer
receives an unused destination in a temporary folder under that cache.
The writer replaces the preview only after the renderer succeeds and
produces a non-empty regular file. A failed render returns the fallback
icon and leaves the old preview in place. This does not validate the
contents of third-party output.

Public catalogue queries
~~~~~~~~~~~~~~~~~~~~~~~~

``gramps.gen.utils.recordsearch.SearchQuery`` accepts manually entered
``terms`` and, only for the appropriate operation, ``surname``, ``birth``,
``death``, ``index``, ``event_place``, ``birth_place``, ``record_role`` and
``publication``. Call ``search_records(query, offset, cancelled)`` off the GTK
thread after consent. ``offset`` is a zero-based multiple of ten through
990. A call sends one HTTPS request to a fixed destination without a browser
session or redirect. The default is GET with a one MiB limit; Archives Portal
Europe uses POST and a Genealogy Online download allows eight MiB.
The socket timeout is eight seconds;
the body reader also checks a 20-second elapsed deadline between chunks.
Cancellation suppresses delivery; it cannot revoke a sent request. The
desktop does not keep a disk cache of searches. Service operators may log
queries. Never send restricted or private records to a public catalogue.

* ``archives``: `Open Archives name search <https://www.openarchieven.nl/api/docs/records/search.php>`__.
  The optional `archive list <https://www.openarchieven.nl/api/docs/stats/archives.php>`__
  and `source types <https://www.openarchieven.nl/api/docs/stats/sources.php>`__
  use separate, user-initiated v1.1 JSON GETs with no query, credentials or
  person context. Never follow returned links. Reject malformed arrays, more
  than 2,000 rows, ambiguous codes and duplicate JSON fields. An empty list
  is not a negative record search. Keep options in the panel only. For an
  authorised name search, send ``archive_code`` and the original ``sourcetype``
  rather than a translated label. Optional ``sort`` values 1–6 select name,
  role, event, date, place and source, respectively. A negative value reverses
  the order. ``country_code`` is a two-letter code. ``exclude_archive``
  sends ``not_archive=1`` only with a selected archive. Check included and
  excluded codes locally against canonical record links. Conflicting record
  keys and invalid items count as omitted. Keep a scalar place or up to 32
  distinct place entries as record context, never as personal claims.
  A filter or sort selection withdraws consent;
  narrowing the list locally preserves its selected code. Do not retry
  automatically. Ignore cancelled replies and retire the list on service change.
  Retain participant roles. ``match`` uses `name and birth year <https://www.openarchieven.nl/api/docs/records/match.php>`__
  without pagination; the provider's query echo is not an independent claim.
* ``archive_births``, ``archive_marriages`` and ``archive_deaths`` use the
  `Open Archives API specification <https://www.openarchieven.nl/api/openapi.json>`__
  operations ``records/getBirths``, ``records/getMarriages`` and
  ``records/getDeaths``. Send ``name`` or both ``name1`` and ``name2`` from
  manually entered ``terms`` and ``second_name``. Optional ``event_year``
  and ``event_place`` apply to all three, ``event_province`` to births only.
  Request ten results at a time. Do not request a language override. These
  are searches, not claims that the service applied every filter. Retain
  returned names and roles; never infer a spouse or a personal date.
* ``archive_record``: the `record detail endpoint <https://www.openarchieven.nl/api/docs/records/show.php>`__
  takes only the archive code, identifier and fixed language. The direct
  form accepts a key or a canonical HTTPS record link with optional ``/en``.
  It never visits the pasted URL. From a listing, ``load_participants``
  requires a key and uses that same transport and validation. The returned
  record identifier or GUID must agree. Reject repeated identifiers and
  unresolved person/event references. Join roles by their explicit keys,
  never row order. Event dates and places remain record context. Only a
  participant's own fields appear on that side of the comparison. Different
  participants have separate decisions, but linking the same document to the
  same local person twice is refused, including the English listing variant.
* ``transcriptions``: `Open Archives transcription search <https://www.openarchieven.nl/api/docs/transcriptions/search.php>`__.
  Use ``q`` rather than ``name``. Show up to five excerpts per listing as
  selectable plain text, without treating highlights as GTK markup, names
  or events. The listing link must match the returned page identifier.
  ``TranscriptionBrowse`` uses one `browse request
  <https://www.openarchieven.nl/api/docs/transcriptions/browse.php>`__ per
  user action. No filters, ``archive_code``, or ``archive_code`` plus
  ``archive_number`` select levels 1, 2 and 3 respectively. Require the
  requested level and exact parent echo. Never follow directory links.
  Keep inventory numbers as text. When searching, require confirmation of
  each requested parent, ``inventory_number``, ``year_start`` and ``year_end``.
* ``transcription_page`` uses `show
  <https://www.openarchieven.nl/api/docs/transcriptions/show.php>`__ with
  one validated page ID and fixed language, never the pasted link, search
  words or local record. Use offset zero even from later listing pages.
  Require the same ID and canonical page URI. Limit text to 131,072 characters
  within the one MiB response, normalise line endings, reject unsafe controls
  and use a read-only, wrapping text buffer. Ignore scan and thumbnail URLs.
  Local find does not repeat the request. The text affects the version hash
  but is not a fact, history field or citation. A changed page needs new
  review. Reject a duplicate citation to the same page across both operations.
* ``wiki``: `WikiTree searchPerson <https://github.com/wikitree/wikitree-api/blob/main/searchPerson.md>`__.
  Given name and surname are required; optional dates use YYYY-MM-DD.
  ``wiki_id``: `getProfile <https://github.com/wikitree/wikitree-api/blob/main/getProfile.md>`__
  takes a single WikiTree ID as ``terms`` at offset zero. Require the
  returned page and profile names to match the request. On every route,
  require a positive numeric ID, a public or open privacy level (50 or 60)
  and an explicit non-living flag. Omit redirected or suppressed rows.
  Never reconstruct withheld values or treat approximate dates as exact.
* ``WikiRelatives(key, identifier, group).load(cancelled)`` uses
  `getRelatives <https://github.com/wikitree/wikitree-api/blob/main/getRelatives.md>`__
  only after a separate action. ``key`` is the displayed WikiTree ID;
  the numeric ``identifier`` stays local to verify the anchor. Send one
  group (``Parents``, ``Siblings``, ``Spouses`` or ``Children``). Require
  exactly one matching anchor and at most 50 group members. Verify each
  member against its map key and apply the same visibility checks. No
  biography, marriage details or recursive fetch. Review decisions and
  citations refer to the relative's own profile, not to the anchor or a
  claim of kinship. These operations are not a suggestions feed.
  For ``Ancestors`` or ``Descendants``, use one `getPeople request
  <https://github.com/wikitree/wikitree-api/blob/main/getPeople.md>`__
  for up to four ascending or two descending generations and 100 profiles.
  Require one successful result key and the original name and numeric ID.
  Walk explicit Father and Mother references between eligible profiles only.
  Skip disconnected rows, withhold paths through hidden people, deduplicate
  shared ancestors and never request a second page automatically.
* ``discovery``: `Discovery search <https://discovery.nationalarchives.gov.uk/API/Help/Api/GET-search-v1-records>`__.
  ``archive``: `Internet Archive advanced search <https://archive.org/advancedsearch.php>`__.
  ``library``: `Library of Congress catalogue <https://www.loc.gov/apis/json-and-yaml/requests/parameters/>`__.
  Access refusal is an error, never evidence of no records.
* ``digitalnz`` and ``paperspast``: `DigitalNZ records <https://digitalnz.org/developers/api-docs-v3/search-records-api-v3>`__.
  The latter requests a collection filter and excludes results without a
  matching collection. Review the content partner's rights before reuse.
* ``riksarkivet``: `Swedish National Archives records <https://github.com/Riksarkivet/dataplattform/wiki/Search-API-records-english-version>`__.
  Check the returned offset and hit count. Captions are not names. Only an
  explicit child's name in a birth register can contribute to name screening.
* ``finna``: `Finna search <https://api.finna.fi/>`__.
  Request identifiers, titles and institutions only, and build Finna record
  links rather than following URLs found in the metadata. Live requests to
  Finna and the Library of Congress were refused during development; the
  adapters have fictional contract coverage, not demonstrated live access.
* ``gallica``: `BnF SRU search <https://api.bnf.fr/fr/rechercher-des-documents-dans-gallica>`__.
  ``SearchQuery("gallica", "Fictionalzz", index="dc.creator")`` selects a
  creator. The other indexes are ``dc.title`` and the default ``gallica``.
  Send one quoted ``all`` expression, with SRU 1.2, ``searchRetrieve`` and
  one-based ``startRecord``. Use the public ``openapi.bnf.fr`` gateway,
  not the historical Gallica endpoint. Allow 6.1 seconds between requests
  in one process. A 429 defers further requests for at least a minute and
  honours longer ``Retry-After`` values. No automatic retry. The
  `provider limits <https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica>`__
  apply across users and applications sharing an address.

  The optional ``gallica`` extra supplies lxml outside Windows. On Windows
  use the native GTK environment's build. Check ``etree.LIBXML_VERSION``
  before any search or parsing; the Windows release floor is 2.15.4. The
  Python package version does not establish which native parser was bundled.
  This is a release requirement, not a claim that a version is risk-free.
  Reject DTDs and diagnostic replies and disable
  entity expansion, recovery and external access. Keep only a Dublin Core
  title and a unique Gallica document ARK under authority ``12148``. Ignore
  thumbnail URLs and unrelated identifiers. Build the HTTPS document link
  locally. Never map creator names or publication dates to personal claims.

For the following eight methods across six services, pass a separate
``access=CatalogueKey(query.method, value)`` to ``search_records``.
Use a key approved for that service and use case. Never include it in the
query, an environment template, a saved profile or a diagnostic. The
transport sends an unredirected header over HTTPS (``Authorization`` for
DPLA, ``Authorization: Bearer`` for Geni, ``APIkey`` for Archives Portal
Europe and ``X-Api-Key`` for the others),
refuses a different destination and
discards echoed keys. GTK masks the value and
clears it on panel exit, cancellation, selection change or reset. A worker
already in flight may hold its copy until the request ends. This is not a
guarantee of secure memory erasure. No sign-up, key management, paid access
or provider endorsement is implied. Tests intercept the transport; these
eight methods have not been tested against live accounts. A 429 response
pauses all methods on that host, with no automatic retry.

* `Genealogy Online Data API 1.0.5
  <https://api.genealogieonline.nl/docs/genealogieonline-api-oas.yaml>`__:
  both operations use a positive 32-bit ``publication`` and a separate
  bearer token entry. Never put the token in a URL, environment template, history
  or citation. No OAuth registration, token exchange or website hint access
  is implied. Check provider approval and download rights separately.

  **List my publications** is an optional, independent ``basic`` request.
  GET ``/v1/publications`` takes no search parameters. Use only the first
  returned page, verify its counts and require unique positive 32-bit IDs
  and plain text titles. Never navigate a returned URL. The chooser keeps
  neither a person nor a review snapshot. It blocks submission of the old
  ID until the user confirms a choice or edits the form. A new token
  invalidates the chosen ID. The listing grants no download authority.

  ``publication_people`` (``basic``) requests one page at
  ``/v1/publications/{id}/individuals`` with ``page`` and the manually
  entered ``gedcom_name``. Map the desktop offset to the one-based page
  number. Validate the returned page, counts, IDs and listing links. Do not
  infer the provider's page size from the desktop offset. Skip duplicate IDs,
  restricted rows and people without a qualifying death date.

  ``genealogy_online`` (``gedcom``) accepts a local name filter at offset
  zero. GET ``/v1/publications/{id}/gedcom?gzip=0`` requests plain text.
  ``GedcomSearch.project`` checks the complete response, including the
  trailer and unique IDs, before returning up to 50 eligible matches per
  page. For longer lists, ``SearchPage.publication`` holds an in-memory
  ``PublicationMatches`` projection: matching IDs, names, vital facts and
  screened direct family labels, with the publication ID, digest and one
  retrieval time. Do not log or serialise it. It has no credentials, raw
  file, offsets, unconnected people, notes or media. ``load(offset, cancelled)``
  accepts a zero-based multiple of 50 within the results. It constructs one
  page without network or disk access. Editing the form, withdrawing consent
  or leaving the panel retires the projection. Local file comparison still
  checks the original digest on every page, including direct jumps. A
  publication reference is plain text, never a clickable API URL, and its
  review identity includes the publication number and file digest.

* ``geni``: `Geni profile <https://www.geni.com/platform/developer/help/api?path=profile>`__.
  A numeric ID at offset zero selects a single fixed-host profile path.
  Require the requested ``profile-`` node ID. The HTTPS people link must end
  in that number or the same response's numeric ``guid``. A browser link is
  not a substitute for the requested API node ID.

* ``geni_search``: `Geni profile search <https://www.geni.com/platform/developer/help/api?path=profile%2Fsearch>`__.
  Send only the entered ``names`` and fixed field and first-page options.
  Reject oversized pages and ambiguous IDs, including every copy of a
  duplicate. Do not follow server-supplied page links. Both Geni operations
  require ``public=true`` and ``is_alive=false``. Compare names and supported
  `event <https://www.geni.com/platform/developer/help/api?path=event>`__
  dates and places for birth and death. Retain available date precision,
  omit ranges and exclude approximate dates from exact year comparisons.
  The fields participate in the review fingerprint, not automatic edits.
  The token and approval do not carry across operations. A local
  fixture cannot establish live application approval or account access.

* ``ape_names`` and ``ape_records``: `Archives Portal Europe API explorer
  <https://api.archivesportaleurope.net/ApeApi/>`__ and its `v5 definitions
  <https://api.archivesportaleurope.net/ApeApi/swagger-ui/swagger.json>`__.
  POST ``query``, zero-based ``startIndex`` and integer ``count`` (10) to
  ``/ApeApi/services/search/eac-cpf`` or ``/ApeApi/services/search/ead``.
  Both directions use ``application/vnd.ape-v5+json``. Check ``startIndex``,
  ``totalResults``, ``totalPages`` and the corresponding ``eacSearchResults``
  or ``eadSearchResults`` field. A page may be shorter than its requested
  size. The two operations share a host throttle but not consent or keys.
  Only unhighlighted ``nameEntries`` for ``entityType=person`` enter local
  comparison. Never convert archival dates into life events. Require a
  repository name or code and a stable identifier. Keep the EAC-CPF and EAD
  references separate even when their internal IDs coincide. The portal
  reference is plain text, not a public record URL. No full records, images
  or downloads are requested. The public version endpoint was checked;
  populated replies and access failures are simulated, not live searches.

* ``trove``: `Trove API v3 <https://api.trove.nla.gov.au/v3/>`__, newspaper
  category only. Use the ``nextStart`` cursor, never a returned URL. Show the
  publication and issue separately from any personal assertions. Skip
  unavailable articles. Persist only a private reference and article locator
  on explicit review, not a copy of the newspaper listing. Check the
  `Trove API conditions <https://trove.nla.gov.au/about/create-something/using-api/trove-api-terms-use>`__.
* ``nara``: `National Archives Catalog <https://www.archives.gov/research/catalog/help/api-getting-started>`__.
  Match the hit ID to the description's NAID and link to that description.
  Only accept an unambiguous ID sort key for ``searchAfter``. A score alone
  is not a supported cursor.
* ``europeana``: `Europeana Search <https://europeana.atlassian.net/wiki/spaces/EF/pages/2385739812>`__.
  Map the offset to a one-based start position and verify the success flag
  and item count. Use credited listings and institutional item links.
* ``dpla``: `DPLA item search <https://pro.dp.la/developers/requests>`__.
  The public examples use a query parameter. Gramps uses only the raw
  32-character ``Authorization`` value accepted by the provider's
  `routes <https://github.com/dpla/api/blob/a5c0f730fbba1333500d03bdf54dd55184609823/src/main/scala/dpla/api/Routes.scala>`__.
  Never fall back to a URL key. Request ``id,sourceResource.title,dataProvider``
  in pages of ten. The `response mapper <https://github.com/dpla/api/blob/a5c0f730fbba1333500d03bdf54dd55184609823/src/main/scala/dpla/api/v2/search/mappings/DPLAMAPMapper.scala>`__
  flattens selected fields and returns a one-based start. Verify the page,
  require a credited title and construct an item link from the DPLA ID.
  Do not follow metadata links or infer personal assertions from a title.

For cursor-based listings, pass the returned ``next_cursor`` as the next
``SearchQuery.cursor`` with its corresponding ``next_offset``. The GTK
controller remembers earlier cursors for the same search only. It does not
chase links, submit another request automatically or follow repeated cursors.

``SearchPage`` separates provider totals, returned hits, omitted results and
the next offset. Interpret a ``ValidationError`` as an unavailable or invalid
request, not an empty page. Page totals can change during a search. Catalogue
titles and event metadata are not automatically treated as personal claims.
The UI issues no automatic searches. Only the explicit query, paging state
and any required service key, or a selected public record identifier, go
to the worker. Selection,
screening and database operations remain
on the GTK thread. The review journal uses a separate namespace with hashed
person and versioned record references. These are pseudonymous, not anonymous.
Do not include the journal in public support bundles.

``HintHistory.entries`` selects the newest matching references with a
bounded heap before loading assessments and receipts. Selection still
examines each reference. ``ReviewPage`` runs this work on at most two
file workers. Filtering reuses the delivered page. A new scope, refresh
or destruction cancels the previous generation. Only GTK may resolve
person handles and render queue entries or chart indicators. Missing
preferences use the existing defaults; unreadable directories, duplicate
JSON fields and invalid policy values must not grant access or reopen a
rejected identity. These records remain separate from the tree's undo log.

``SearchReview.cite`` rechecks the database instance, current handle, revision,
comparison snapshot, permissions and attached locators. It writes a private
source, private low-confidence citation and selected person's citation link
in one ``DbTxn``. It imports no personal assertions. Decisions are independent
of tree undo. A changed provider result requires fresh consideration.

``SearchReview.cited_ids(database, active, hits)`` matches the visible page
against direct citation references on the selected person, not citations on
related events or other people. It indexes exact locators and recognises both
supported Open Archives language links. It returns only matching result IDs.
Participants can share a locator without sharing a review decision. The GTK
filter never retrieves another page or stores reference text in the journal.
An incomplete read leaves comparison available but withholds attachment.

``SearchReview.capture`` captures the tree revision before reading the
selected person and checks it again after reading their local context.
Decision and citation checks repeat that guard, including on read-only trees.
The GTK page stores text and visibility filters only in memory. A follow-up
keeps a separate parent snapshot and starts with an empty filter. A new
search, page, tree or person drops the prior page's filters and approvals.
The new-or-reopened queue excludes unreadable decisions. It is independent
of citation status. After a decision the view rebuilds or retires the old
controls before notifying the chart. A notification or redraw failure cannot
undo the journal write or authorise a second one.

``SearchReview.cite_many(database, active, hits)`` returns the citation
handles in input order. It accepts one to three reviewed results, checks
all local decisions, refuses repeated or already attached document locators
and commits the person once. A failed second write rolls back the first.
The write path always rereads citations. Catalogue and shared attachments
recheck the writable tree revision after resolving references and on entering
the transaction, so an intervening edit invalidates the prepared group.
The GTK comparison is page-local, not a saved list. Changing its membership
invalidates all approvals. A new search, page, filter, decision or tree
discards the group. Read-only views may compare but cannot attach evidence.

FamilySearch historical hints
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Leave ``GRAMPS_FS_RECORD_HINTS`` empty unless the deployed application has
approval for `FamilySearch hinting <https://developers.familysearch.org/main/docs/integrating-hints>`__.
The values ``beta`` and ``prod`` opt in only to the matching configured
environment. This is a deployment switch, not permission or a credential.
A verified session, connected tree, current linked ID and open identity
review are still required. No password or session belongs in an environment
template, test fixture or report. The application cannot infer approval
from a user having an account. A refused request is not retried automatically.

``HistoricalHintRequest`` captures one short-lived read with no reference to
the database. It uses the approved direct or HTTPS middleware path, requests
the current user tree and up to 20 historical matches for the linked person,
then rechecks tree context for non-empty results. It does not request scans
or record details. The UI displays only pending collection names and provider
confidence. It rechecks the session, authorisation generation, linkage and
tree before delivery and browser navigation. Source Linker handles the
actual decision. Results do not enter local citation, AI or review history.

Tree matching is separately disabled by default. Only set
``GRAMPS_FS_TREE_MATCHES`` to ``beta`` or ``prod`` for an approved deployment
in that environment. The same local scope and HTTPS checks apply. The
`match endpoint <https://developers.familysearch.org/main/reference/readtreepersonmatches>`__
is requested with ``collection=tree&status=pending&count=20``. The
`duplicate response <https://developers.familysearch.org/main/docs/read-person-possible-duplicates>`__
can include relatives. Locate the single person whose ID matches the entry,
not the first person. Ignore private, living and uncertain profiles. Where
living status is absent, require a death date with one past year. Never
follow provider merge links, infer a decision from missing status, or send
the local side of the comparison. Review any changes on FamilySearch itself.

Comparison, prompts and translations
-------------------------------------

``gramps.gen.merge.diff.diff_dbs(old, new, user, *, include_dna=False)``
returns ``(changed, added, removed)``. Changed entries contain the class name
and both records. Other entries contain the class name and one record. The
comparison orders handles within each class. It ignores ``change`` timestamps
and display text and sort keys for equivalent structured dates, not free-text
dates or historical new-year conventions. The default ten classes retain their
original order. Opt in to both DNA classes only on compatible backends. Neither
tree is closed. ``diff_db_to_file(old, filename, user, *, include_dna=False)``
returns ``None`` on importer rejection and closes its temporary database on
success or error. Direct callers of ``import_as_dict`` own accepted imports.

Use ``with user.progress(title, message, total) as step`` to guarantee cleanup.
A zero total represents indeterminate work. ``UserBase.prompt`` returns a
boolean. Supply the exact ``default_label`` to request a positive default;
omit it for destructive choices. Interactive CLI prompts reject end-of-input
and ambiguous displayed choices. ``auto_accept`` is a separate caller choice.

Run ``python po/update_po.py -t`` to locate gettext. ``-p`` rebuilds the
template; ``-g`` and ``-x`` add GTK or XML messages. Extraction stages a
temporary catalogue beside the target, uses explicit GTK translation rules
and publishes only after the requested commands succeed. ``-k language.po``
checks a language and ``-m language.po`` updates it. Both also accept ``all``.
Do not use a successful extraction as a measure of translated language coverage.

Native transfer and settings contracts
--------------------------------------

``DdTargets`` keeps the existing record identifiers and payload shapes for
in-process extensions. Native targets request ``Gtk.TargetFlags.SAME_APP``.
``native_drop_rows(context, selection, *targets)`` checks the GTK source and
requested atom before decoding a batch. ``read_native_value`` resolves only
exported native record and field types; the separate database reader does
not enable this class catalogue. It accepts both flat and grouped row
indices. ``native_drop_handle`` requires exactly one non-empty handle. A gallery
handles ``text/uri-list`` separately. The clipboard's own move token is valid
only for the captured drag, widget, model and database. These boundaries do not
make third-party plug-ins or arbitrary serialised data safe to run.

``settings_parser()`` and ``read_data_tree(filename)`` are for local catalogues,
not for importing Gramps XML. They reject document type declarations. Reports,
document generators and tools parse into a detached collection; a failed read
retains the previous values and sets ``load_error``. Saving stages and parses the
new XML, checks the last read digest and uses the existing settings replacement
helper. A stale writer leaves the newer file in place and logs a warning. This
is optimistic conflict detection, not a cross-process lock.

``find_revisions`` returns revision number, localised date and description.
``check_out`` accepts a listed revision, not a symbolic name, branch or range.
The archive adapter recognises separate GNU utilities and the Windows dispatcher
with its companion command scripts. A working GNU ``diff`` is needed for later
revisions. The XML reader receives only a successful, non-empty binary checkout
in a disposable directory. Revisions contain records and media references, not
copies of the media. Keep the source tree and media backups separately.

Storage and cache boundaries
----------------------------

``JSONSerializer`` in ``gramps.gen.lib.serialize`` keeps the existing
``json_data`` column. The adapter in ``gramps.gen.lib.json_utils`` writes
compact Unicode text with the Python standard library. A read accepts text
or UTF-8 bytes, including escaped Unicode pairs. Compare decoded values rather
than float spellings. No bulk rewrite or profile migration is required.

``string_to_data`` returns a lazy ``DataDict``. ``data_to_string`` excludes
the in-memory ``_object`` cache at every depth. Stored records must not
contain that cache, even under escaped field names. ``string_to_object``
restores the requested type; ``data_to_object(None, Person)`` still represents
a lookup with no row. A stored JSON null is not a Person. Metadata has a
separate envelope: sets, tuples and the database owner have explicit readers.
An owner must be a ``Researcher`` and cannot supply a cached object.

Do not silently coerce a non-text field name, unpaired surrogate, duplicate
decoded key, non-finite number or integer outside ``[-2**63, 2**64 - 1]``.
On a read error, preserve the original and investigate on a disposable copy.
Undo and redo validate the encoded snapshot against the target table and
handle before an insert or update. Secondary fields come from this same
payload, not a potentially stale object cached by a caller.

``DbBsddb.load`` requires write access, explicit upgrade consent and a closed
source. The desktop prepares a checked ZIP with a unique name. The converter
streams the Berkeley tables into a private SQLite database on the same volume,
then opens that database through the ordinary schema upgrader. It checks storage
after close, rechecks the source and publishes without replacing an existing
SQLite file. The backend selector changes last. ``DbUpgradeRequiredError``
signals the switch to the caller, which must reopen SQLite without further
upgrade authority. This is not a general locking protocol: no other programme
should use the legacy tree during conversion.

``read_legacy_value`` reads one historical value and limits global lookups to
legacy sets and byte-string conversion, plus ``Researcher`` for SQLite metadata
only. This compatibility reader does not make an unknown database trustworthy.
Verification marks retain the original file format. A newer digest, a redirected
file or an incomplete read prevents replacement. The comparison is optimistic;
it does not provide inter-process locking.

``CacheProxyDb`` is for read-only work. It keys entries by record class and
handle. ``clear_cache(handle)`` invalidates all cached classes for that handle,
including filtered or missing results. ``clear_cache()`` releases the entire
cache. The verification tool scopes its separate person and family caches to
weak references to their source database. A successful ``LRU`` lookup promotes
the entry; membership checks do not. Iteration uses an ordered snapshot.

Report and notification contracts
---------------------------------

``Callback.connect`` returns a subscription key for a declared signal.
An emission snapshots keys in registration order, not the bound methods.
Disconnecting a key before its turn cancels that delivery. Adding a listener
does not extend the current emission. ``disconnect_all`` also retires keys
on nested dispatch stacks. Ordinary callback exceptions remain observable
through ``capture_callback_errors``; successful notification is not proof
that a transaction committed. This is synchronous dispatch, not a thread
marshalling mechanism.

``EnumeratedListOption.set_items`` replaces the available choices. With
``xml_items=True`` it prepares both the source descriptions and the local
labels before emitting ``options-changed``. Read the source descriptions
with ``get_items(xml_items=True)`` when translating in the report locale.
Use ``add_item`` to append. Clearing the choices clears both descriptions.

``choose_destination`` returns the confirmed path or ``None``. It does not
open the target for writing. The report dialog owns destination validation
and replacement consent. A format-specific option additionally checks that
its mode, extension, current value and availability survived the modal loop.

``Html`` iteration yields the original leaves in document order. ``str``
renders those leaves as one string. ``write`` calls its sink once per leaf
or inline fragment, preserving indentation resets. The traversal stores
depth rather than retaining increasingly long indentation strings. Reusing
a fragment in different branches is valid. A reference to an active
ancestor raises ``ValueError``. A sink may already have received earlier
lines, so keep output staged until rendering succeeds.

Windows test isolation
----------------------

Run tests from the repository root with the existing GTK environment and
``build/share``. The source environment in ``.env.example`` is illustrative;
set absolute process-local paths before importing Gramps. For example::

    $env:GDK_BACKEND = 'win32'
    $env:GSETTINGS_BACKEND = 'memory'
    $env:GRAMPSHOME = Join-Path $PWD ('build/test-' + [guid]::NewGuid())
    $env:XDG_CONFIG_HOME = Join-Path $env:GRAMPSHOME 'config'
    $env:XDG_DATA_HOME = Join-Path $env:GRAMPSHOME 'data'
    $env:XDG_CACHE_HOME = Join-Path $env:GRAMPSHOME 'cache'
    $env:TEMP = $env:TMP = Join-Path $env:GRAMPSHOME 'tmp'
    New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
    $env:PYTHONNOUSERSITE = '1'
    .\scripts\run-gtk-tests.ps1 -TestModule gramps.cli.test.clidbman_test

For the full Windows run, enumerate ``git ls-files 'gramps/*_test.py'
'aio/test/*_test.py'``. Convert each path to a dotted module name without
the final ``.py``. Run each module in a separate interpreter with a new
``GRAMPSHOME``; locale, identifier prefixes, GTK and plug-in registration
are process-wide. Keep skips separate from passes. The PyPI end-to-end
module requires access to the public package index.

Run ``python -m unittest discover -s test -p test_familysearch_sync_schema.py``
in another isolated profile to cover the standalone schema migration tests.
Use separate ``unittest discover`` invocations for ``test`` (``*_test.py``),
``test/GrampsLogger`` (``*_Test.py``) and ``po/test`` (``*_test.py``).
Discovering only lower-case suffixes misses both legacy logger modules.
The merge-reference suite needs the separate CliMerge and ExportRaw add-ons.
Do not use a real profile to make optional dependencies available.

The wheel hook uses a separate temporary staging directory when
``build/share`` already exists. It packages newly generated resources and
leaves the previous resources, test evidence and other builds intact.

Portable Windows delivery
-------------------------

Use Python 3.14 on 64-bit Windows with ``packaging``, a reviewed GTK 3 UCRT
runtime, the Windows keyring libraries, the .NET Framework C# compiler and
``msgfmt``. Supply a freshly generated resource tree and a new output name.
For example, with local inputs under ``build``::

    python scripts/build_portable_desktop.py Gramps-Setup-local --setup `
        --runtime build/portable-base --resources build/share `
        --runtime-inputs build/portable-inputs

Omit ``--setup`` for a folder rather than an installer. The builder neither
downloads packages nor starts Gramps. It refuses an existing output folder.
With ``--release-channel github-release`` the programme source must be
clean. The builder limits source, documentation, image and data directory
copies to the committed tree. Temporary CLI exports and untracked files
are not release inputs. Prepare the resource and runtime trees separately;
the source list does not establish the provenance of those inputs.
Do not use a research profile as a source of runtime files. The runtime base
supplies GTK, its resources, the frozen dependency archive and compatible
extension names. The base itself must come from a trusted installation.
The Windows builder requires the Exiv2 and GExiv2 libraries and matching
GExiv2 type information. Test the installed reader with a fictional JPEG
containing a known description and date. A file check alone does not prove
that the native binding works. In other distributions without that binding,
the Media view explains what is missing without interrupting startup.

``RUNTIME_PACKAGES`` and ``UCRT_PACKAGES`` in the builder specify exact
filenames and SHA-256 digests. Obtain the universal Certifi, urllib3 and
setuptools wheels from their matching PyPI release files. For Pillow, CPython,
OpenSSL (both ABI families), SQLite and zlib use the **ucrt64** packages from
the MSYS2 repository, not Windows CPython wheels or MSVCRT DLLs. Before
changing a pin, compare PyPI file digests or verify the MSYS2 detached package
signature against trusted packaging keys and compare repository metadata.
Retain the source, signer and digest evidence independently of the payload.

Windows legacy tree reader
~~~~~~~~~~~~~~~~~~~~~~~~~~

The frozen base may include only part of ``bsddb3``. Do not copy its missing
Python files from a different interpreter or rely on a system database DLL.
Setup excludes the old frozen and unpacked modules, their metadata and
``libdb-6.2.dll``. Conversion uses the existing ``berkeleydb.db`` interface.
There is no change to the SQLite schema, backup, reopen or publication rules.

Prepare these inputs outside the application and any tree directories:

* Community `libdb <https://github.com/berkeleydb/libdb>`_ LTS
  ``v2026.10.7.1``, commit ``defea6df0ba6b8618fa6331a34f3d808b4aa52eb``.
  Verify the signed commit using ``git verify-commit`` with the independently
  trusted GitHub web-flow key identified in the XML section. The signature
  covers the source commit, not the resulting binary.
* `berkeleydb 18.1.21 <https://pypi.org/project/berkeleydb/18.1.21/#files>`_
  source archive and the same pinned MSYS2 Python archive as Setup. Put
  both in the offline input folder. The recipe checks both SHA-256 digests.
* PowerShell 7, Git, Windows tar with Zstandard support, Visual Studio 2022
  Build Tools (MSVC 14.44.35207 x64, Windows SDK 10.0.26100.0) and release
  CPython 3.14 x64 headers. Use a fresh build name each time. Run the
  script in a child process so the tool paths apply only to that build::

    pwsh -NoProfile -File scripts/build_berkeley_runtime.ps1 `
        -Source build/libdb -Inputs build/portable-inputs `
        -PythonInclude .venv-gtk/env/include -BuildName legacy-reader

The recipe exports the pinned Git objects into a new build directory. It
links the static x64 library to the Python extension and imports Python
symbols from the actual UCRT interpreter. The community fork uses calendar
versions, not Oracle's API numbering. Select the binding's 5.3 feature set
in the extracted header, retaining the real library version and runtime
version check. Use MSVC thread-local storage for the binding's C thread-local
variables. The ZIP includes both licences and source locations. Compare its
digest against ``RUNTIME_PACKAGES`` before copying it to the offline inputs.
Never substitute an unreviewed binary or change a pin just to make it pass.
When updating the sources, build twice in independent folders, compare the
archives and run the packaged transaction and conversion checks described
in ``desktop7_coverage.rst``. The normal wheel does not contain this ZIP.

Windows XML dependency
~~~~~~~~~~~~~~~~~~~~~~

Do not use the unpatched MSYS2 Expat 2.11.0-1 package. R29 uses a local
build of the upstream libexpat/libexpat post-release source at Git commit
``28488cf1dfbf09362a2870a7ad1f1babe658e29a``. This is not a new upstream
release. The GitHub web-flow signature covers the merge commit, **not**
the DLL or Setup executable. Verify the commit with ``git verify-commit``
and the independently obtained GitHub signing key fingerprint
``968479A1AFF927E37D1A566BB5690EEEBB952194``. Use a clean checkout with
``core.autocrlf=false``. Verify ancestry with ``git merge-base --is-ancestor``
for each upstream fix:

* CVE-2026-137951: ``e263ba0223b802e24d2541f6140f667cef505e86``
* CVE-2026-137992: ``ae1ada35c87169f48202ac37b007c27c92cc5a61``
* CVE-2026-139881: ``506dc1424afcfea4837f3b402aa9de0ce44e08b4``
* CVE-2026-141595: ``d6febd894fd9e1df62af203d16bd478f7e7e50b4``
* CVE-2026-141596: ``c878885fe8fbee8b63ab2d7068be70c83cd7f1b4``

From the dependency checkout, with Visual Studio 2022 Build Tools
(MSVC 14.44.35207, Windows SDK 10.0.26100.0) and CMake on PATH::

    cmake -S expat -B out -G 'Visual Studio 17 2022' -A x64 `
        -DEXPAT_BUILD_TOOLS=OFF -DEXPAT_BUILD_EXAMPLES=OFF `
        -DEXPAT_BUILD_TESTS=ON -DEXPAT_SHARED_LIBS=ON `
        -DEXPAT_BUILD_DOCS=OFF -DEXPAT_MSVC_STATIC_CRT=ON `
        '-DCMAKE_SHARED_LINKER_FLAGS_RELEASE=/Brepro /INCREMENTAL:NO /OPT:REF /OPT:ICF'
    cmake --build out --config Release --parallel 4
    ctest --test-dir out -C Release --output-on-failure

Repeat in a separate output directory and compare SHA-256 digests. Supply
``out/Release/libexpat.dll`` and ``expat/COPYING`` in the runtime input
directory as ``expat-<full-commit>.dll`` and ``expat-<full-commit>.LICENSE``.
Both files must match ``EXPAT_INPUTS``. Do not change a pin to accommodate
an unexplained mismatch. The library still identifies itself as 2.11.0;
the staged DLL digest, not that string, distinguishes the patched build.
The source revision and both input digests are recorded in build-info.json.
The Windows builder checks the four wide position functions needed by the
bundled ``pyexpat`` extension and the reported DLL version in a short-lived
process so the build directory can be released. A successful build is not a substitute for
starting the packaged application and exercising XML import and export.

R28 application-only Windows update
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Close Gramps and run ``Gramps-7.0.0-R28-Update-Setup.exe`` to update the
registered R7 installation. This is not a fresh installer or a security
update. It keeps the original executable, Windows libraries (including
affected Expat), shortcuts, uninstaller and profile. Do not use untrusted
XML files. The application revision is ``beef71c87``; the base package
name remains R7. The separate Migration edition is not a supported target.

Build with ``.\scripts\build_r28_update.ps1`` in a Windows checkout with
both pinned Git commits and the .NET Framework 4.x compiler available.
Only the update executable in ``dist/Gramps-R28-Update`` is distributed.
It contains application sources from Git, not a copy of an installation.
For isolated testing, ``--target <absolute-folder>`` selects a local R7
installation without prompts. Exit codes are 0 for success (including an
already updated installation), 1 for failure and 2 for cancellation.

Setup checks the launcher and application files before applying changes.
It keeps replaced files under ``R7-backup-*`` in the installation folder
and attempts rollback on write errors. Keep that backup if recovery is
needed. A power interruption is not covered by in-process rollback.

Full Windows runtime packaging
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The builder checks the bytes it actually reads. It replaces the interpreter,
standard library and selected native extensions as a set, filtering superseded
modules out of ``library.zip`` and the unpacked library. It checks local
keyring distribution files against their installed RECORD hashes, excludes
installer-specific metadata and regenerates the packaged file lists. This
checks consistency, not the identity of the original publisher. It never
reads credentials. Runtime trust roots and DLL search paths are application
local. ``build-info.json`` records the input digests and hashes of programme
files, excluding itself. Check the setup digest independently, then compare
fresh and upgraded programme files to the unpacked payload before and after
launch. Only use fictional profiles for launch and round-trip checks.

The portable folder's launcher configures the embedded Python interpreter
before its first import. The launcher embeds ``scripts/portable_desktop.manifest``
for a UTF-8 process code page and long paths on supporting Windows systems.
It runs as the invoking user and does not enable long paths system-wide.
``HOME`` and ``XDG_CACHE_HOME`` point into the portable profile for native
libraries. It sets five local module search paths, disables
site initialisation and bytecode writes, and keeps profile paths and runtime
environment changes inside the child process. Its new profile is empty; no research tree,
account credentials or old portable profile is copied. The single-file Setup
embeds that same payload and offers a separate installation or an in-place
update. Update stages outside the destination, swaps only managed programme
paths, preserves ``profile`` and unrelated user files, rolls those programme
paths back on failure, and checks for a running destination executable both
before extraction and immediately before the swap. Interactive Setup shows
the installed and proposed builds, including when both say 7.0.0. If Gramps
is open, save and close it, select **Check again**, then **Upgrade**.
Checking never starts the installation. Upgrade and separate installation
remember their own folder choices while the window is open. Setup does
not stop running applications or schedule a background update. A named
mutex prevents two copies of Setup in one Windows session working on the
same normalised target. During a swap the launcher is removed before its
libraries and restored last. Setup rejects a linked
destination, links within managed programme paths, and files or directories
of the wrong kind at managed names. It does not traverse the profile. The
setup/uninstaller sources are ``scripts/portable_setup.cs`` and
``scripts/portable_uninstall.cs``. Generated runtime resources come from the
supplied resource base with current source data/artwork overlaid; missing
``.mo`` translation catalogues are compiled automatically from ``po/*.po`` so
all bundled locales ship in the package, while internal workspace notes
(``docs/ux`` and ``docs/project-separation-*.json``) are excluded. The
distribution's ``setup-info.json`` identifies the Setup executable digest;
the installed ``setup-info.json`` records the installation mode, package
and previous build, not a file manifest. Uninstallation verifies shortcut target
ownership before removing Start Menu or Desktop links.
Current GTK/platform/translation behaviour requires separate runtime evidence.

Application-level database lock removal
---------------------------------------

``DbGeneric.load`` no longer creates a ``DBLOCKFN`` (``lock``) marker file and
clears any legacy ``lock`` file when opening a writable tree. ``write_lock_file``
remains as a compatibility no-op, ``lookup_family_tree`` and
``CLIDbManager.is_locked`` always report unlocked, and ``open_database``,
``ArgHandler.check_db``, ``CLIManager._read_recent_file``, and
``DbManager.run`` open trees without lock refusal or "Break the lock?" dialogs.
The ``-u`` / ``--force-unlock`` CLI option remains accepted for script
compatibility. ``gramps/plugins/db/dbapi/sqlite.py`` configures a 30-second
``PRAGMA busy_timeout`` and uses ``BEGIN IMMEDIATE`` for writable transactions
(retaining ``BEGIN TRANSACTION`` when opened read-only).

Native owner Address authoring boundary
--------------------------------------

I deep-copy the complete Address before binding postal/contact/date/privacy
fields and citation/Note tabs. Parent Save can therefore serialize only the
preceding Address while the child remains unaccepted. The five-argument
constructor, original-object managed-window key, direct Save entry and legacy
same-object acceptance callback remain.

The shared ``OwnerDetailAcceptance`` helper in ``editsecondary`` now owns the
ordered owner/list/original-object/tree guard used by both Address and URL tabs.
It snapshots complete persisted fields, checks the original open writable tree,
list identity and ordered object identities, and stages accepted fields into
the same original object exactly once before the native add/edit callback.
The existing ``EditSecondary`` behaviour for other editor types is unchanged.

Rejected Address drafts stay open. Callback uncertainty blocks replay and does
not roll back unknown owner-side effects. Cancel restores only the detached
child; shared Citation/Note saves remain independent from Address membership.
Accepted additions scroll by identity only while the same owner/model survives,
and queued sources are removed on retirement. Complete private snapshots and
callback closures are released through native secondary-editor cleanup.

Native owner URL authoring boundary
----------------------------------

I bind ``EditUrl`` fields to a complete detached ``Url`` while retaining its
six-argument constructor, original-object window key and direct Save entry point.
Native secondary-editor Cancel/restoration acts on the detached object. Parent
Save therefore cannot commit an unaccepted child URL draft. Complete path,
description, custom type and privacy retain their existing serialisation and
explicit raw-address Jump behaviour.

``WebEmbedList`` supplies a detached acceptance callback that captures original
tree/path/open/write state, owner/list lifecycle, ordered object identities and
the exact original URL fields. It rechecks that capture before copying accepted
fields into the same original URL object. Accepted additions append that identity
once; accepted edits rebuild it once. Duplicate value rows remain independent,
and native owner Save/Undo is unchanged. Queued post-add scrolling resolves the
accepted identity in the current visible model and is cancelled on retirement.

Legacy callbacks still receive the original URL identity after explicit
acceptance; ``None`` means success and explicit ``False`` retains the draft.
Callback uncertainty blocks replay and does not claim rollback of owner-side
effects. Retirement releases captured private contents and callback references.

Native Place-format catalogue publication
----------------------------------------

I deep-copy the original Place catalogue and track original row identities
separately from their numeric persisted indices. All field edits, Add/Remove and
explicit default choices stay local until Apply. Full remains protected;
invalid active levels retain their fields instead of leaking through selection
changes. Existing slice/``p`` offsets, duplicate names, language, reversed order
and street semantics remain. Unavailable street/default values remain explicit.

The editor captures original catalogue/list/object identities and every field,
Preferences/tree context, selected default and exact XML bytes or absence.
Publication rechecks that context, persists detached formats, then publishes the
remapped default, live catalogue and existing no-argument callback once. Cancel
never invokes acceptance. Complete Preferences models suppress transient change
signals and restore the numeric default, including a labelled unavailable value.
Choosing a default is required if an unavailable index would be rebound to a new
row. Native display falls back to Full for an out-of-range index without rewriting
the saved preference.

``PlaceDisplay.save_formats()`` retains its existing live-catalogue call and
adds optional detached formats/file-baseline arguments. It writes the unchanged
XML schema into a same-directory temporary file, flushes/fsyncs it, rechecks the
saved baseline and replaces the destination. Failed preparation leaves the
preceding file intact. Complete XML loads publish together; malformed/empty
files cannot leave a partially appended catalogue. No new IDs enter the schema.
The file checks are optimistic; separate processes are not mutually locked.
Confirmed unchanged-file failures permit explicit retry. Conflicts or uncertain
outcomes retain the draft and block replay, with saved-file and live-display
completion reported separately.

Native Name-format draft publication
------------------------------------

I keep inline Name-format rows in an independent GTK model. A provisional Add
has no live registry ID and cannot become the default. Entry previews and
acceptance use canonical translated/quoted templates without XML escaping.
``NameDisplay.validate_format`` strictly compiles both native cooked/raw paths
and evaluates the existing example; it does not cache error fallbacks. Ordinary
format rendering keeps its existing fallback and compilation defaults.

Preparation uses a detached NameDisplay copy and the native Add/deduplication
API. Publication binds formatter wrappers through the live ``set_name_format``
API, avoiding closures over copied catalogues. Exact original tree/path/open/
write state, complete registry, metadata and defaults are checked before
publication. Complete accepted models are prepared first; GTK selection
callbacks are held while the live definitions and custom metadata, including
inactive formats, are published and choices are rebuilt by ID.

Esc/unfinished Close affect only the independent draft. Invalid or conflicting
templates retain their text and original row identity. A pre-publication failure
restores captured registry/metadata; unconfirmed restoration or failure after
publication blocks replay and retains recovery text. The normal metadata
persistence lifecycle remains, with no new transaction or forced disk flush.
Remove retains inactive definitions and falls back only for a removed default.
Saved inactive/unavailable display and sort IDs receive honest Name Editor
choices while preserving native default rendering and unchanged serialisation.

Native embedded Note-link drafts and Undo
----------------------------------------

I capture the original editor/buffer/owner/tree/path, complete styled-text
serialisation and half-open selection or exact LinkTag identity and every range
before opening the nonblocking Link Editor. Acceptance rechecks that capture
and editable state. Per-type target drafts retain literal malformed/unavailable
recorded addresses. Picker/new-record generations reject retired or superseded
drafts; target resolution uses the original tree. Saved record edits remain
separate native operations.

``UndoableStyledBuffer.replace_link`` records the complete before state before
changing any tag. It replaces the captured ranges under native Undo suppression,
records the complete after state and appends one nonmergeable style action.
Normal style/change notifications follow the completed action. Existing text,
other formatting and all ranges of the edited LinkTag remain. Native Undo/Redo
reconstruct the saved styles through the existing action handlers.

The five-argument ``EditLink`` constructor and ``callback(uri)`` contract remain;
``None`` still means acceptance and explicit ``False`` leaves a rejected draft
open. Callback failure blocks replay. Retirement releases captured private Note
content, target drafts and the callback. ``EditUrl`` remains a separate workflow.

Native Name grouping and acceptance
----------------------------------

I keep ``EditName`` cleanup free of Name writes. Every unaccepted close restores
the original serialised Name in the same object, while accepted grouping
normalisation occurs on a detached candidate before callback publication.
SurnameTab's existing update/post-rebuild callbacks are connected after field
initialisation, covering surname edits, primary selection, add/remove and order.
Inherited grouping follows the current primary surname; a deliberate local
choice survives later surname changes. Guarded programmatic updates preserve
that distinction and never re-enable read-only grouping fields.

The native local/global decision branches remain. Prompts use the current
surname's mapping, and acceptance checks the exact Name, override choice,
original database/path/open/write state and mapping again after confirmation.
The Name callback is attempted once. Callback/cleanup failures retain explicit
uncertainty and cannot replay acceptance. Name identity, complete serialisation,
surname semantics and Person Save staging remain.

Shared mapping writes still occur after closing the Name Editor, retaining the
native deferred-rebuild contract. Their original owner and mapping are checked
before publication; failures distinguish already accepted Name staging from
unconfirmed shared mapping. DBAPI grouping body failures abort only an owned
low-level transaction. Enclosing transaction authority, commit uncertainty and
the existing person-groupname-rebuild notification contract remain.

Shared Tag organiser priority publication
----------------------------------------

I retain native Up/Down ordering, shared name/colour saves and non-batch priority
Undo. Complete catalogue reads precede visible row clearing and establish an
exact handle/priority baseline. Initial read failure disables mutation while
leaving explicit reload available. Close prepares the full priority proposal,
checks catalogue membership and priorities again inside ``DbTxn``, and commits
fresh Tag copies so independent current name/colour values survive.

Visible priority cells change only after the transaction normally returns.
Conflicts and failures keep the modal order draft. A body-complete exit failure,
or an attempted write without a fresh unchanged-priority proof, prevents replay.
Failure after a confirmed save is labelled saved presentation failure and also
blocks further catalogue mutation. Explicit reload confirms draft replacement;
explicit discard and window-close confirmation affect local ordering alone.

Native additions extend the expected priority baseline without silently rebasing
other saved priority changes. Completed shared Tag authoring and owner membership
remain separate. Existing deletion rules are retained; a failed deletion no
longer claims rollback and blocks further catalogue mutation while retaining
its error and any saved-catalogue read failure. This does not change backend
transaction or Undo semantics.

Detached shared Tag authoring
----------------------------

I retain ``EditTag(db, uistate, track, tag)`` and add optional exact ``dbstate``
and native append-priority context. The editor uses ``Tag(tag)`` as its draft,
preserves the complete saved baseline and the caller object's separate baseline,
and keeps modal validation failures open. Native RGB conversion and duplicate
names remain. Before and inside the existing non-batch transaction, saves check
the original database/path/open/write state, absence of another transaction and
the exact saved Tag snapshot. An independent priority change cannot be replaced
by a stale whole-record commit.

``saved`` and ``return_tag`` describe confirmed success. The supplied Tag is
updated only after success and only if its own captured state is unchanged.
Native new-tag assignment and organiser Add/Edit consume explicit success and
check original ownership; editor row updates find the typed handle rather than
reusing a stale iterator. New native tags compute their initial priority at save,
while legacy callers retain their supplied new-tag priority by default.

Commit-stage exceptions remain uncertain and prevent repeated saves. Earlier
failures allow explicit retry only when a fresh read matches the original Tag
(or shows the attempted new handle absent) and no native transaction remains.
Reload stages current saved values, confirms draft replacement, then rechecks
the exact snapshot before publication. Original-tree callbacks disable writes
without changing the draft. Close disconnects those observers and releases
unpublished values. The organiser's existing priority and deletion workflows
retain their own semantics; owner checks now also cover their tree lifetime.

Detached native calendar transitions
-----------------------------------

I track ``EditDate``'s control calendar separately from its retained Date copy.
The control calendar advances after an empty or populated transition, so a
later draft is interpreted in the calendar selected for those controls.
``build_date_from_ui()`` captures six native values without rendering; the
candidate helper commits pending numeric input and applies ``Date.set()`` to a
detached copy. It also retains explicitly cleared text. No change to core Date
validation, conversion, calendar definitions or New Year semantics is made.

Calendar changes capture the old New Year before updating any controls. Empty
dates set the selected calendar explicitly; populated dates use native
conversion when their candidate calendar differs. Dual-date Julian handling
remains native. Complete replacement month models retain the ComboBoxText
schema, and numeric/month bounds reject values the controls would clamp.
Publication suppresses intermediate callbacks. Failed transitions restore the
original models, selector and literal fields, retaining an explanation through
the calendar's trailing validation signal.

One sensitivity policy covers numeric/text-only mode, compound dates,
Gregorian pickers, fixed New Year and the Julian dual-date lock. Gregorian
preview rendering follows validation and cannot feed back into field changes.
User picker edits update all changed components before validation. Original
callback entry points, constructor, detached OK result and Cancel behaviour
remain available to native callers and extensions.

Integrity repair lifecycle and retained outcomes
-----------------------------------------------

I retain ``Check``'s constructor-driven GUI/CLI entry contract and ``BatchTool``
consent, all repair rules, their order, the family convergence loop and the
legacy cross-table precheck. The operation captures its original database and
path before consent and rejects an unavailable owner or existing transaction
before repair. Owned progress wraps native event dispatch with owner checks;
missing-media actions and replacement choosers recheck that owner before writes.
Their modal cleanup now runs even if a decision fails.

Repair transaction entry, completed rule body, normally returned transaction,
reference-map maintenance and view notification remain distinct stages. A
normally returned transaction confirms saved repairs; body/abort/commit failures
do not imply rollback, particularly for non-ACID batch backends or errors after
SQL commit. Failed outcomes use retained counters without claiming saved fixes.
Confirmed repairs retain the original detailed report where records remain
readable; report construction and display failures cannot replay repair.

``Callback.signals_enabled()`` exposes instance suppression independently of the
global flag. The tool restores only suppression it acquired and closes each
owned progress meter once, retaining cleanup errors. View refresh checks the
original owner, available instance notifications and absence of a pending native
transaction. Optional report recovery requests only view notification.

DBAPI reference-map rebuilding retains its tables, serializer and callback
contracts. It aborts body failures only when it began its own low-level
transaction; an enclosing transaction retains its authority. A rollback failure
uses the existing ``DbWriteFailure`` with both errors. Commit failure stays
uncertain and is not followed by a speculative abort or repair replay. Backend
batch semantics remain unchanged.

Shared CSV dialect identity and pre-open resolution
--------------------------------------------------

I use the gen-only ``gramps.gen.utils.csvdialect`` resolver in the native settings
page, bounded import assessment, import execution, ``CSVTab`` and ``CSVWriter``.
``csv.dialect`` and ``csv.delimiter`` remain the shared configuration keys.
``__gramps_custom__`` is the stable Custom identity; the resolver also accepts
legacy English and current-language Custom labels without changing preferences.
Other names retain Python's registered-dialect semantics. Unrecognised older
translations and unavailable add-on dialects require an explicit choice.

The settings page selects its initial controls before connecting change handlers,
preserving unknown saved names and literal delimiters during construction. Only
explicit choices publish settings; the original callback entry points remain
available. Custom delimiter changes also retain the stable identity. Invalid
Custom delimiters remain visible with deliberate recovery; registered formats
use their own delimiter independently of the saved custom delimiter.

The resolver materialises and validates a complete native dialect. Both writers
resolve it before opening/truncating output and use the resulting frozen dialect
object. Import execution resolves before starting its write transaction; invalid
settings raise the existing import exception. Bounded review uses the same
resolver and reports the actual resolved delimiter. Existing quoting, registered
format options, platform encoding/BOM/newline behaviour, export boolean returns
and assessment limits remain. Successful resolution does not guarantee later
file-write success or make the whole export atomic.

Native typed selector result and preview retention
-------------------------------------------------

I retain ``BaseSelector`` constructor, native model arguments, column
declarations, search/exact-match hooks and object-returning callbacks. Explicit
Find/Clear capture the full native search tuple; sort and passive rebuild use
the last successfully applied tuple. An optional SearchBar preparation callback
captures the selector query before native status updates service pending events;
the original apply callback still receives no arguments. Request serials stop
superseded or retired applications after those updates. A candidate model is constructed before
the visible model is replaced. Publication checks the original database object,
path, open state, request serial and skip set. Failed preparation retains the
preceding model and its query/sort/marks with explicit request retry. Native
construction remains synchronous; it has no cooperative builder interface.

I preserve marked record identities and native group references, expansion,
keyboard cursor and viewport anchor independently of single-row ``goto_handle``.
``SelectCitation`` discriminates Source/Citation using each node's ``secondary``
flag rather than guessing from handle presence. Acceptance reads every marked
native object from the originating tree before returning any result and checks
the unchanged selection. Missing/read-failed entries retain the dialog. The
existing Person group activation, Place alternate-name column and subclass
getters remain. SearchBar stops post-apply focus/status work after destruction.

Media previews stage an offscreen strip in idle slices of at most four items or
twelve milliseconds between items. An individual native record/thumbnail read
is synchronous and cannot be interrupted within that call. Original tree,
selection generation, selected handles and Media signal revision must still
match before publication. Failure retains a complete earlier strip and explicit
stale/retry feedback. Media changes invalidate work without automatic read retry.
Models retain handles rather than whole Media objects; close/tree retirement
removes the source, disconnects observers and clears private previews. Gallery's
multiple-choice route consumes native Media objects and creates references from
their handles. This does not change the selector's single/multiple return types.

File thumbnail freshness retains the existing thumbnail helper's policy.

Original Columns configuration and retained presentation
--------------------------------------------------------

I retain the original ``ColumnOrder`` positional arguments and no-argument
``on_apply`` callback. Native ListView supplies optional proposal/read callbacks
bound to the exact configuration window, view schema and original database/path.
The proposal keeps existing rank/visible/size keys, with widths in pixels mapped
by model-column identity. It retains hidden and elastic widths rather than mixing
``PersistentTreeView.get_columns_size()`` font-relative values into pixel sizes.
Draft replacement is staged completely; toggles follow the current model.
Keyboard move buttons act only on that draft and preserve the fixed tree column.

I use the existing layout schema and string-returning ``apply_layout`` contract.
It now prepares a candidate model before column publication and temporarily
observes native saved-record signals. Publication rejects changed database/path,
model, applied query, column settings or positional spacing. The latest Find
draft, selection, native expanded groups, sidebar drafts and scroll are captured
after preparation. ``build_tree`` consumes a supplied presentation model without
destroying the retained original. Failure restores owned settings and the
original complete model; independent settings remain intact. Native construction
remains synchronous. Named layouts keep their explicit saved sort, while original
Columns Apply keeps its first-visible-column ascending reset.

Original Columns requests session publication separately from persistence.
The page checks ``save_with_result()`` and retains exact applied settings for a
save-only retry. That retry checks original-owner availability and unchanged
column values, and does not invoke model construction or Find. Reload retains
the old draft until a complete current draft is prepared and asks before replacing
unpublished edits. The existing configuration-close recovery remains available.
Font-relative spacing is cleared as part of column publication and regenerated
after allocation using the existing exact-model/database/active-view guard and
normal application-setting persistence cadence.

Detached book composition and complete catalogue recovery
--------------------------------------------------------

I retain intentional ``Book(..., exact_copy=True)`` section sharing. The native
``exact_copy=False`` path captures identity, all seven layout/output settings and
every section occurrence before invoking fresh report constructors. Plain scalar
and container values are copied without traversing a database, menu, handler or
service. Unsupported object types and cyclic graphs identify the affected option
and abort preparation. Repeated report IDs retain independent ordered sections
and stylesheet names. ``BookItem.set_option_values()`` applies detached values
through both native handler and menu contracts; opening saved compositions uses
the same path. New report defaults remain available when an older saved entry
does not define them. Custom paper-size setters copy their input arrays.

Save prepares the continuing composition before changing the saved map, source
identity or dirty flag. It then rechecks the original tree/path, current
composition/name and confirmed saved-entry identity before publishing the native
save and replacement. Existing report constructors and callbacks remain native;
arbitrary add-on side effects are outside this preparation guarantee.

``BookList.parse()`` reads the full source before using a detached book map.
UTF-8 and legacy system-encoding fallback remain. Complete structural parsing
and all required report construction precede publication into the existing map
object. Root/element hierarchy, duplicate book/option names, list lengths and
margin positions reject destructive partial interpretations. Failure retains
the previous complete map and a visible ``get_load_error()`` with file/book/report
context; construction remains non-raising. Missing files remain an ordinary empty
catalogue case. External entity retrieval is disabled.

Native Open/Manage/Save guard complete-read availability. Explicit retry keeps
the current composition; pending saved edits are discarded only after explicit
confirmation and a successful complete read. Read/write failures retain local
selectable recovery details. The CLI book action reports read failure with an
error exit before name lookup. Existing staged deletion and deferred close-write
contracts remain. XML-character checks, content signatures, resolved targets and
the native permission-preserving replacement helpers protect complete UTF-8
writes. File comparisons do not lock another writer during the final replacement
interval. Unsupported values retain the existing XML type representation rules;
detachment does not claim a new serialization format.

Detached native database-owner editing
-------------------------------------

I bind the original nine ``MonitoredEntry`` controls to ``Researcher(original)``
and retain the complete ``serialize()`` baseline, including inherited fields.
Preference-to-draft copy changes only the nine exposed fields. Applying rechecks
the captured database object/path, open state, write permission and unchanged
owner before calling the existing ``set_researcher()``. This retains native
metadata-close/export semantics and does not introduce record Undo or force a
backend metadata transaction. Backend errors are distinguished by a fresh owner
reading: unchanged values permit explicit retry; matching applied or uncertain
values block a repeated application.

Preference copying captures the nine keys and draft values before a separate
scope confirmation, then checks both again. ``save_with_result()`` uses the
existing complete settings persistence. Failure restores only captured values
still matching the proposed copy, verifies restoration even when a notification
raises, and retains independent edits. Contact values and exception messages are
not logged. If the editor retires during copy, future setters/save are stopped
and rollback finishes before managed window-size persistence can run. Tree
replacement disconnects the observer and releases monitored draft references.

Transactional native report stylesheet management
------------------------------------------------

I preserve the public ``StyleSheetList`` constructor, ``SheetParser`` callbacks,
writer hooks and successful ``save()`` return value. Complete reads stage a
detached map and publish into the existing map object only after parsing succeeds.
Missing files remain an ordinary constructor case; malformed XML, invalid
attributes and incomplete style/table structure retain the preceding complete
map and a recoverable ``get_load_error()``. Repeated explicit reads retain the
original overlay semantics. External entity retrieval is disabled.

``create_draft()`` copies every style and its captured file identity. The native
manager and inner editor stage independent changes. ``apply_draft()`` prepares
the publication copy, persists the whole draft, and only then updates existing
readers. Cancel and failed Save never publish draft edits. The manager calls its
report callback only after persistence, and reports a callback failure as a saved
result. The legacy ``GuiStyleOption`` route updates its options only after manager
acceptance. Combo and manager rows retain exact stored keys independently of
localised labels; missing selected keys resolve explicitly to ``default``.

I serialise every original paragraph/font/table/cell/graphics control before
creating a same-directory temporary file. XML attribute whitespace and graphics
paragraph names are escaped; characters XML cannot represent are rejected.
Explicit UTF-8 bytes are written, flushed and synced before replacement through
the existing permission-preserving ``configmanager`` helpers. Resolved symlink
targets remain in place, while read-only and hard-linked targets are refused.
Content signatures are compared before staging and again immediately before
replacement, preventing known stale drafts from overwriting external edits.
These comparisons do not lock out another process during the final replacement
interval. Temporary-file cleanup is independent of save success.

Native add-on preparation and recovery
-------------------------------------

I share ``AddonPreparation`` across ``AddonManager`` Install/Update and the
original scheduled/manual ``UpdateAddons`` notification workflow. An iterative
dependency traversal freezes the entire graph before extraction, detects native
ID cycles and retains exact existing registration ownership. Bare ``do`` IDs
remain compatible. Missing IDs resolve uniquely within the requester's catalogue
origin, then uniquely across enabled catalogues; ambiguity never uses list order.
Catalogue origin plus ID remains the acquisition and recovery identity, while
runtime registration continues to use the original global plug-in ID.

I check external requirements across the plan before preparation and consult
``addons-allow-install`` for each missing Python module. Local operation details
retain complete archive/pip messages, dependency results and the stopping stage.
Explicit Retry survives metadata updates that remove the usual Update control;
the captured catalogue content and current enabled origin are rechecked. A
retired manager stops subsequent side effects and releases its recovery state.

``load_addon_file`` retains its boolean contract and optionally appends extracted
registration directories. I rescan only those directories, confirm the requested
ID/type/version, and keep registration failure separate from activation.
``reg_plugins(load_ids=...)`` limits startup hooks and rule integration to the
requested IDs and propagates scoped activation failures; omitted ``load_ids``
retains the original loading contract. ID and Python module caches
prevent an updated module from being described as active. A dependency needing
restart propagates that result to dependants. Existing hidden settings, GUI icon
loading, native hooks/rules and explicit manual restart remain in place.
I retain pending restart IDs in the native manager for the process lifetime,
including new Views and failed hooks after module loading. Closing a catalogue
window or explicitly reloading modules does not prove those native workflows
were reconstructed; their restart requirement is not silently cleared.
An explicit ``reload_plugins`` groups previous successes and failures by
directory and file. Each group shares the refreshed module or a failure
record for each identity. A rescan clears the registry's two indexes together.

Update rows preserve original columns 0–6 and append Project/Outcome at 7/8;
``ListModel``'s trailing object column retains the complete offered snapshot and
its origin/ID/version/archive key. Sorting uses row references rather than saved
iterators. I freeze selected unfinished entries and resolve every selected graph
before batch files change. Explicitly selected dependency releases participate
in that resolution; competing releases for one runtime ID are refused. Completed
archive steps retain exact registration objects/signatures, full local journals
and activation/restart outcomes, so shared selected dependencies and retries do
not re-extract completed code.

Native progress counts only frozen selected entries. Cancellation is serviced
between synchronous requirement, module, extraction and activation steps and
leaves remaining entries pending. A failed dependency suppresses repeat attempts
for its dependants while independent selected entries remain executable. The
notification window stays open for result inspection and Retry Selected; only
Close returns its native modal loop. Its legacy ``rescan`` still signals possible
file changes, while ``registration_handled`` prevents the two native entry routes
from repeating a broad registration/reload after scoped handling. ID-based
previously-seen preferences and original notification tuple formats remain.

Both catalogue readers reject late generations after owner retirement. Add-on
Manager stages complete rows before publishing and retains its old reading on
retrieval or construction failure. Selection and scroll are captured immediately
before successful replacement, so choices made during retrieval survive. Python
install preference changes refresh current actions locally without fetching a
new catalogue. Update notifications retain original offered entries and outcomes
when their complete dependency-catalogue refresh fails.

Captured native add-on diagnostics
---------------------------------

I append ``PluginDiagnostic`` snapshots to the legacy registered/loaded models
at columns 5/6, retaining existing ID, status and exception-column contracts.
Rejected registration decisions have their own reading and never become expert
action targets. Native scanner/failure/success lists are detached before staging
complete replacement models. Metadata refresh preserves surviving occurrence
selection and current sorting without registration rescans or code imports.

Snapshots freeze full local text, descriptive fields, exact occurrence keys and
the original ``PluginData`` object plus ID/type/version/source signature. Expert
Load/Edit/Hide recheck that identity. Hide/Unhide uses fresh manager state and
does not write a stale iterator after synchronous reload notifications. Original
GUI load and default-file-open routes remain. Reload requires its exact response;
cancellation and other responses cannot trigger it. Catalogue issue buttons
hand their captured decision to the same status/reader workflow.

I retain raw diagnostics in a read-only native reader. Its separate report adapter
provides a non-emitted record with empty message/arguments and frozen exception
type/callsite metadata, without exception objects or traceback frames. The existing
report UI normalises call sites and keeps raw/system details excluded by default.
No unrelated live log buffer is included. Managed ownership retires readers,
private buffers, metadata observers and report children when their owner closes.

Exact online Help and diagnostic handoff
---------------------------------------

I use ``help_target`` for the shared native manual and Welcome links. Relative
wiki titles retain the existing locale suffix and MediaWiki anchor encoding;
already-localised titles avoid a second suffix. Default-page sections survive.
Absolute HTTP targets retain their exact query, encoding and existing fragment.
An explicit section is appended only when the absolute target has no fragment.

``launch_url`` captures desktop acceptance independently of page loading and
reports launcher exceptions without harvesting their potentially private
arguments. ``display_url`` retains the existing immediate opening and offers
native recovery only after failure. Retry reuses the captured URL; explicit
Copy changes only CLIPBOARD. The owner controls reader destruction, retry and
focus restoration. No networking, browser configuration or automatic retry is
introduced. The diagnostic assistant uses independent tracker feedback and
copies only the tracker URL. Copying it retires the current report-copy claim;
the selected diagnostic draft and raw-detail opt-ins remain intact.

Managed editor contextual Help
------------------------------

I install the window-level Shift+F1 fallback after ordinary GTK key handling.
Annotated fields retain their own descriptive metadata. The shared editor Help
registration declares the existing button without replacing its callback;
unregistered dialogs can expose their native Help response. The main action
selects only visible owned active/modal windows before using the main window.

``ControlShortcut`` providers describe the original tab, list and surname-cell
handlers using explicit text and current button/edit availability. They read no
field contents, tooltips or record-derived titles. I keep the native handlers
and modifier rules unchanged; application shortcuts retain their separate guide.
Providers release on widget destruction. A local explanation captures the exact
owner, control and Help route, avoids duplicate readers, destroys with its parent
and rechecks that route before dispatch. Focus returns only to the surviving
original control. Add-ons can declare their own metadata through these hooks.

Please consult the API documentation, and the development section of `our wiki <https://gramps-project.org/wiki/index.php?title=Portal:Developers>`_\ .

Native Undo queue ownership and outcomes
---------------------------------------

I bind Undo History to the captured open database ID, object and undo manager.
Rows carry native transaction objects; a full ordered fingerprint retains their
journal ranges, timestamps and descriptions. Detached replacement models publish
only after complete reads, preserve transaction selection and unblock handlers in
``finally``. Clear confirmation and each multi-step dispatch recheck that exact
owner, queue fingerprint and next transaction. Tree retirement erases readers.

The journal reader uses ``DbTxn.get_recnos()`` and ``get_record()`` to retain every
ordered occurrence. Before/after records decode into fresh detached native
objects, including all primary record types and styled Notes. Reference entries
and undecodable payloads remain literal. No current-tree label lookup is used.

In ``DbGenericUndo``, I apply native journal reversal/order and reference updates
inside the backend transaction, then move queues only after a known commit.
Notifications follow the saved state; their failures do not change a successful
result into a retry. Begin failure does not abort an unowned transaction.
Successful pre-commit rollback preserves both queues. Failed rollback or uncertain
commit latches the manager; reopening the dialog cannot clear that state. Custom
backends retain their own contracts and need equivalent outcome semantics.

The main Undo/Redo routes release busy cursors in ``finally`` and distinguish
aborted, saved-with-display-failure and uncertain outcomes. A missing history
window is checked explicitly; inner refresh errors are reported separately.

Native Clipboard capture and reuse
----------------------------------

Source/Citation attributes, DNA attributes and shared-ancestor evidence use
their existing ``sattr``, ``dnaattr`` and ``sharedancestor`` targets and complete
native payloads. Destination entries come directly from each registered wrapper's
target objects, retaining add-on flags and IDs even outside the global catalogue.

I retain wrapper constructors, registrations, native target names and four-field
tuple/list contracts. The receiving instance's full catalogue decodes list
payloads, including add-ons. Secondary copies preserve their full original
payload and repeated fields. Primary links bind the exact captured database;
secondary linked availability uses native recursive embedded-reference inventory
with the existing Tag policy. Missing records and read failures retain readings.

Outbound tuples use Clipboard-owned copy identity and no source reorder index.
Drag begin captures ordered wrappers/payloads and model/tree ownership; data-get
serves the requested supported atom and rechecks availability. Local Clipboard
ordering resolves exact retained rows and never requests source-record deletion.
List-view drag batches label each handle with its actual record target, including
mixed Source/Citation Tree rows. Complete decoding precedes publication; capture
failure removes only rows from that batch.

I expose detached copied fields and complete styled Notes separately from guarded
live editing/navigation. Reader removal, tree retirement and window closure erase
reader buffers and captured menus. Database, configuration, model, selection and
window subscriptions have owned lifetimes; closing retains only the intended
Clipboard model. Generated filter expressions escape each current literal ID
and refuse unavailable captured records rather than widening a partial selection.

Native bookmark ownership
-------------------------

I keep the eleven typed bookmark handlers, configuration names and subclass
hooks. Each manager owns its database subscriptions and menu generation. Only
the displayed manager publishes ``GoToBook``; callbacks capture the tree,
collection and generation, then reread the target before dispatch. Rendering
never edits the collection. Missing dependent labels fall back to the target ID.

The organiser captures its original database and collection, keeps unavailable
rows and resolves displayed handles against the live ordering. I retire it on
tree transitions and finalise its original changes once across managed close,
Close and Escape; Help keeps the session open. Native bookmark metadata
persistence remains separate from record transactions. Generic navigation uses
the view's declared type and group; Citation Tree rejection remains typed.

Typed native History and recent navigation
-----------------------------------------

The recent tree registry uses the same regular-file destination check as
native XML export. It applies existing file protections before writing and
flushes the staged XML before replacement. A Windows sharing or lock conflict
can wait 25 ms then 75 ms. Each attempt checks the staged and destination
identities, sizes and timestamps again. A conflicting change stops the save;
this is not a merge of edits made by separate Gramps sessions. Access denials
and failed writes are not retried. The previous list is not deleted first.

On Windows the shared replacement helper gives ``ReplaceFileW`` a private
sibling recovery directory. If publication fails after displacing the old
file, the helper restores the matching original only when the destination
is absent. A concurrent destination is never removed for recovery. If the
original cannot be put back, look beside the destination for the logged
``.gramps-previous-`` folder and compare ``original`` before restoring it.
On success only the previous file with its expected identity is discarded.

Saved switches accept booleans, integers 0 and 1, and their explicit text
forms. Other literals use the registered default rather than Python truthiness.
An unknown switch on an add-on project disables that row. Broken rows and
invalid legacy numeric settings do not prevent later settings from loading.
An in-memory settings manager requires an explicit filename to persist data.

``History`` preserves repeated navigation visits independently of unique MRU
recency. Bounds are checked before cursor changes. Deletion maps original visit
positions to survivors, preserving the exact current occurrence when possible;
only deletion of that occurrence selects a preceding or following neighbour.
Empty/reset/rebuild paths emit an empty active identity. Original Person startup
selection and native future-branch pruning remain. Database subscriptions are
owned and disconnected when rebinding; retired database signals cannot modify
the current history.

``NavigationView`` releases Back/Forward locks in ``finally`` and updates both
boundary controls from actual cursor state. Empty activation clears selection
and dispatches the native view's empty-record path. Recent menus select the newest
MRU tail while excluding the current record. Captured callbacks bind database,
history object, native type/group and menu generation, then re-read the exact
target. Label failures retain history rather than deleting or redirecting records.
Active-view dependent-record and display observers refresh labels; inactive
views cannot publish the shared recent section. Original actions, accelerators
and mouse controls remain.

Source and documentation are implemented without execution checks. GTK signal,
menu, view-empty-state and callback behaviour, backends, add-ons, localisation,
accessibility and platform parity remain unverified.

Native Citation visit ownership
------------------------------

The five original ``Citations`` registrations reuse ``ReferenceGramplet`` with
a ``TreeStore`` staging hook. Original Source-grouped column indices and the
persistent preference key remain. A single traversal drives rendering and tab
visibility; direct EventRef evidence is no longer omitted by presence detection.
Person scope retains own-Family EventRef visits, names, attributes, addresses,
associations, media and LDS Places. Other roots retain their original narrower
scopes. No repeated reference, Family occurrence or nested evidence visit is
deduplicated.

Hidden row keys include the complete structural visit path and Citation-list
index. Entries copy the evidence object's fields, shared Citation/Source signatures
and every owning primary record in the visit's lineage. Menu callbacks capture
these entries; original tree/root/revision and fresh lineage signatures guard
dispatch. Source rows edit the shared Source; Citation rows keep shared Citation
editing independent of detail-owned evidence.

Direct maintenance uses ``EvidenceAttachmentTarget``. Enclosing secondary routes
use ``EventParticipation``, ``MediaAttachmentTarget``, ``RecordAttributeTarget``,
``RecordDetailTarget`` or the reusable GUI ``PersonDetailTarget`` helper.
``persondetails.py`` matches native payload identity and full ordered detail
snapshots without importing or constructing a navigation view. Nested reference
attributes open their exact enclosing participation/attachment, with the inner
position retained in the explanation. Owner Save and separate shared-record
saves remain unchanged. Missing links remain visible without synthetic records.
Source add/update/delete/rebuild signals now refresh dependent readings.

Complete replacements preserve exact unchanged selection; cancellation/failure
keeps previous groups. Tree retirement clears grouped caches as well as tables.
Native reads, serialisation, formatting and final GTK publication remain
synchronous. Source and documentation are implemented; GTK/backend/add-on,
localisation, accessibility and platform behaviour is explicitly unverified.
No execution checks were run for this batch.

Native Note and To Do Gramplet ownership
--------------------------------------

``Notes`` and ``NotesOf`` reuse ``ReferenceGramplet`` for complete detached
readings and exact hidden payloads. Entries copy full Note serialisation and
styled text alongside ``EvidenceAttachmentTarget`` with the original index in
the owner's complete ordered Note list. Native ``NoteType.TODO`` filters known
Notes without compressing maintenance positions or deduplicating handles.
Unavailable links retain an unresolved row. ``NoteNotes`` keeps the single active
Note contract. Preview uses ``Note.FORMATTED``/``Note.FLOWED`` wrap semantics;
``page_index`` does not shadow the base ``current(snapshot)`` lifetime method.

``ToDo.create_for_owner`` preserves the existing separate native Note save and
immediate attachment transaction. Its callback captures database/type/handle and
ordered Note handles before opening ``EditNote``. It ignores subsequent active
selection, checks the original tree and saved Note, rereads the owner inside
``DbTxn``, compares the complete attachment list and commits that fresh owner.
An unavailable/changed attachment target leaves the independently saved Note
available and reports the failure. It never commits mutable ``self.obj``.
New reuse uses the exact selected native To Do Note and stages its append through
``capture_append`` in the owner editor; owner Save remains explicit.

``ToDoGramplet`` keeps whole-tree scope independent of active navigation. It reads
all native To Do Notes and every returned backlink context, including missing
owners; owner menus carry fresh typed signatures. Standalone Note creation and
explicit owner-selection reuse remain separate. Tree retirement clears retained
styled content, inventories and menus. Source and documentation are implemented;
no execution checks were run for this batch.

Native backlink-owner Gramplets
------------------------------

The original nine ``Backlinks`` registrations reuse ``ReferenceGramplet`` for
complete retained discovery and exact typed actions. Native backlink iteration
preserves backend order and repeated returned pairs; keys include the per-pair
encounter occurrence. The original Type/Name/Date displays, date sorting and
conditional Date visibility remain. Copied root/owner signatures bind editors,
menus, navigation and drag payloads to their originating tree and revision.
The explanation explicitly distinguishes owner backlinks from field/reference
occurrence enumeration; no secondary identity is inferred.

``drag_begin`` captures the original selected entry. ``drag_data_get`` freshly
resolves that captured root/owner and checks the requested native atom before
emitting the unchanged ``(atom_name, id(self), handle, 0)`` pickle payload.
Later selection cannot redirect it. Existing drag targets remain, and DNA Test
owners use the already-existing ``DNATEST_LINK`` contract; no DNA Match or
unknown add-on drag format is invented. Actual owner types dispatch their own
native editor, including DNA owners returned by the backend.

Middle-click and menus select/capture their actual pointed owner; keyboard
activation, native read-only inspection and Make Active remain. Saved native
owner/display changes, including DNA namespaces and rebuild signals, retire
stale actions and schedule complete replacement. Missing owners retain visible
identity. Tree retirement clears private tables/menus/drag ownership. Native
queries, one-record copying/formatting and final GTK publication remain
synchronous. GTK/backend/platform/add-on and accessibility behaviour is unchecked.

Native Gallery attachment authoring
----------------------------------

The six original Gallery registrations reuse ``ReferenceGramplet`` complete
reading, captured-root dispatch and optional keyboard-table handling. Each
``MediaAttachmentTarget`` holds the full ordered deep-copied owner list and exact
index; repeated Media/crop occurrences are never deduplicated. Staged native
``Photo`` widgets and table rows publish after complete same-revision preparation.
Original orientation and screen-height image sizing remain; non-image widgets
now also retain native Media navigation context. Missing records, missing files
and thumbnail failures remain distinct visible occurrences.

``GalleryPhoto`` overrides only these Gramplets' Photo gestures. Context menus
and keyboard actions bind captured entry/root/tree ownership. Explicit file
opening compares fresh owner/Media payloads, resolved path and captured regular
file stat identity; it never dispatches a stale cached path. This is an ordinary
stat comparison, not a content hash or atomic file-open guarantee. Read-only
viewing/navigation and native read-only record inspection remain available;
attachment writes keep native manager/privacy/permission controls.

Creation/reuse calls ``add_media_attachment``. Reference edits/removal/order call
``edit_media_attachment``, preserving the Event ``gallery_list`` versus other
owners' ``gallery_tab`` contract and native payload-identity selection. Owner
Save and separate Media/evidence saves remain distinct. Saved Source/Citation
owners now refresh their actual galleries, along with Media/dependent display
changes. Tree retirement clears private tables/paths/photos/menus. Thumbnail
decoding, native file/record reads and final GTK attachment remain synchronous.
GTK, platform/backend/add-on and accessibility behaviour is explicitly unchecked.

Native reference Gramplet authoring
----------------------------------

``ReferenceGramplet`` shares complete-reading and action lifetimes for the
original Events and Children Gramplets. Its native scheduler prepares detached
``ListStore`` rows in bounded generator slices. Complete replacements keep the
original ``PersistentTreeView`` columns and preference keys. Hidden row payloads
retain root/tree/revision, full owner and linked-record signatures, Family-list
occurrence, exact reference index and the ordered reference snapshot. Sorting
never becomes reference identity. Selection restoration requires the same exact
key and copied reference signature.

Events captures ``EventParticipation`` and dispatches reference edits through
``edit_participation``; creation/reuse uses ``add_owner_event``. Person's direct
references precede each partner Family occurrence. Children captures
``FamilyChild`` with both parent slots and invokes ``edit_child`` or the existing
``add_family_relationship``/``add_person_relationship`` previews. Every repeated
ChildRef remains; the other-parent Spouse column retains ``find_spouse`` meaning.
Owner-editor Save, native evidence/privacy, reciprocal links and Undo contracts
remain the persistence boundaries. No reference is directly committed here.

Menus bind the originating snapshot and payload rather than later selection.
Dispatch freshly resolves captured root/owner signatures; shared-record editing
also compares the linked record. Saved Person/Family/Event/Place changes and
display changes retire stale actions and schedule replacement. Complete rows
survive cancellation/failure; missing records keep editable owner-reference
maintenance routes. Tree retirement removes private rows, menus and observers.
Native reads, copying one object, native formatting and final GTK sorting/model
attachment remain synchronous. These source changes have not been exercised in
GTK or checked across backends, platforms and add-ons.

Native custom-filter authoring and persistence
---------------------------------------------

``EditFilter`` reconstructs exact rule classes with copied arguments and
regex/case flags using the XML constructor contract. Definition signatures
guard changed originals; normalised names prevent collisions, and rule edits
preserve order. Accepted drafts survive failed persistence. Native sidebar
callbacks run after saving and retain their original selection contracts.
Plugin-supplied definitions remain cloneable and separate from user entries.

``Rule.filter_references()`` declares ``(namespace, argument_index)`` pairs.
``MatchesFilterBase`` declares slot zero; native Person relationship wrappers
declare their slots, including Deep Relationship Paths slot one. Add-ons can
override this metadata hook. Arbitrary values are never inferred as references.
Cross-namespace dependency traversal uses an early visited set; deletion binds
the complete confirmed inventory rather than later selection.

``FilterList`` stages complete file/string loads and retains prior definitions
on malformed XML, unavailable classes or incompatible arguments. Global reload
keeps its previous complete instance on failure. Plugin enumeration no longer
appends transient plugin entries into persistent namespace lists. Save writes a
same-directory temporary, flushes/fsyncs, rechecks the loaded digest and uses
``os.replace``. This protects failed writes and ordinary stale-window saves;
it is not filesystem compare-and-swap against uncoordinated external writers.
Separate draft export and explicit reload support manual conflict recovery.
Arguments escape whitespace without trimming; legacy ``sequence`` is retained
for explicit repair and remains unsupported by native evaluation.

Test retains ``GenericFilter.apply`` and native namespace inventories.
``ShowResults`` prepares exact-handle rows and detached models in bounded GTK
slices, publishes complete tables and observes tree/record/display lifetimes.
Captured rows survive revision changes; stale editor actions retire and tree
retirement erases private data. No background evaluation thread or automatic
record acceptance is introduced.

Native immediate-family occurrence reading
-----------------------------------------

``RelativesGramplet`` reuses ``LineageGramplet`` lifetime, exact native editor,
occurrence-window and bounded full-copy handling. Its own reader stages an
``UndoableBuffer`` with original theme-aware ``LinkTag`` links and a detached
occurrence ``TreeStore`` together. Bounded slices cover partner Families,
children and all parent-Family ChildRefs. Only complete preparations replace
the prior summary/table; same-root scroll position and exact table selection
survive. Person/Family updates now participate alongside add/delete/rebuild.

Partner selection retains the original father-slot comparison. Partner Family,
child and parent Family ordering and numbering remain; parents are mother-first
and include all saved parent Families. Exact keys include direction, Family-list
position, slot, ChildRef position and copied reference signatures. Every matching
parent backlink is retained, with explicit absence/ambiguity and no inferred
biology. Missing references produce readable occurrences rather than name-display
failure. Tree retirement erases text/link data and independent readers.

Summary links carry occurrence keys rather than generic current-database Person
links. A local handler preserves native single-click navigation and double/right-
click editing through captured ownership. A just-clicked double-click keeps its
original exact handle across the intentional navigation, provided saved revision
and original tree still match. Native theme link styling and buffer APIs remain.
No shared generic link dispatcher or plugin registration/settings are changed.

Native lineage occurrence reading
---------------------------------

``LineageGramplet`` shares reading/lifetime handling between the original
``Ancestor`` and ``Descendant`` registrations. It stages detached native
``TreeStore`` results using iterative depth-first frames and bounded native
Gramplet slices. A branch-local handle set shows closing cycle edges without
globally deduplicating legitimate repeated paths. No Python recursion or new
Descendant depth cap is introduced. Captured tree/root/revision/global-depth
ownership prevents mixed-state publication and retires stale native actions.

Descendant edges retain recorded partner-Family and ChildRef positions plus
complete copied ChildRef signatures. Ancestor edges retain the main parent
Family, father/mother slot and every matching ChildRef signature. Missing
records remain explicit rows or Event explanations; absent matching ChildRefs
do not infer biological relationships. Ancestor generation numbering/depth,
native primary fallback selection, date abbreviations, Name/Birth columns and
sort keys remain. Saved Person/Family/Event and display/configuration signals
participate in refresh; configuration observers disconnect on instance disposal.

Complete publication restores surviving exact selection and collapsed paths.
GTK model sorting, expansion and final attachment remain synchronous display
operations. Independent ``LineageOccurrence`` windows retain selectable exact
provenance and open only captured current native handles. Delayed menu actions
bind their table and occurrence rather than a later selection. Tree retirement
closes readers/menus and erases pending/complete private content.

Copy uses bounded iterative traversal of all sorted captured rows, including
collapsed branches, retaining ``model_to_text``'s original Name/Birth indentation
and generation-prefix format. Clipboard replacement occurs after complete
preparation. A blocking native getter, Event formatting operation or GTK display
operation must return before cooperative interruption. Native plugin IDs,
dimensions, navigation groups and absence of custom instance options remain.

Native manual input-data correction
-----------------------------------

``RemoveSpaces`` remains a read-only finding tool, with no ``BatchTool`` warning
or automatic normalisation transaction. Complete Person/Place field inventories
and exact owner signatures stage in bounded GTK idle slices under original-tree
and saved/display revision ownership. Original primary-Name scope and Place
coordinate predicates remain. The old duplicate latitude check now reads and
labels longitude. Literal values and Unicode character codes are retained.

Finding identity includes object type, handle, field and surname-component
position. A complete replacement compares active field keys with the previous
complete result: remaining/new findings, freshly resolved values and removed
owners/fields are distinct. Replacement updates both tables under a publication
guard before selection callbacks can resolve row indexes. Saved Person/Place
signals coalesce a replacement read; failed/cancelled scans publish no partial
model. No unchanged failure is automatically retried.

Editor dispatch resolves the original captured database and checks the complete
owner signature before invoking the full native Person/Place editor. Native
read-only/save/Undo semantics remain. Tree retirement disconnects observers,
pending readers and callbacks and erases complete values/resolution history.
Native enumeration, individual record reads and coordinate interpretation remain
synchronous; interruption occurs between preparation operations.

Native Name authoring batches
----------------------------

``namereview.NameBatchReview`` retains the original ``BatchTool`` Undo-history
warning and each tool's original geometry/manual route. Both registered tools
stage complete Person inventories, exact proposal rows, marks and combined
detached operations in bounded GTK idle slices. Full serialized Person
signatures protect unrelated saved fields as well as Name fields. A fresh
complete source/proposal/settings comparison precedes the original batch
without intervening GTK dispatch. Reading/cancellation/settings errors perform
no writes. Complete replacement preserves surviving exact selection and marks.

``PatchNames`` retains original Person order and primary-Name analysis, title /
nickname / given-name-prefix detection precedence, separate GEDCOM compound
reconstruction and native action order. Component traversal state resets for
each surname, preserving later components. Primary/origin/prefix/connector
fields and native trimming remain. Combined preview and writes use the same
detached transformation; compound replacement can supersede prefix editing.
All original candidate Person commits remain, even with no selected actions.
Editable regex-fragment settings replace the old dialog that ignored Cancel.

``ChangeNames`` retains native surname-catalogue discovery and literal selected
strings. Exact primary/alternate Name occurrences expose the difference between
catalogue and ``find_surname_name`` scopes. Once matched, every component uses
the original ``name_cap`` algorithm, including patronymic components; blank
components remain literal. Shared group keys synchronise marks across their
catalogue/occurrence rows. Matching Persons retain one commit visit each.

Both writes restore signals in ``finally``. Failed batch state is uncertain;
no rollback guarantee is made. Display rebuild and completion callback failures
are distinguished from a returned save, retaining recovery explanations and
preventing immediate repeated acceptance. Native editors resolve captured exact
Person handles and signatures. Tree retirement releases staged/complete private
content, observers and pending readers. Native catalogue/handle enumeration,
single-Person analysis/copying, detail formatting and batch writes remain
synchronous; cooperative interruption occurs between preparation operations.

Native ID reordering review
--------------------------

``reorderidreview.IdReorderReview`` owns the original tree and complete option
tuple. Its detached plan stages every namespace inventory, full serialized
record signature, exceptional-ID decision and ordered commit visit in bounded
GTK idle slices. Original sorted-handle order, integer-preserving formatting,
sequential Change arithmetic, Keep predicate and namespace-local exceptional
rules remain. Integer extraction/formatting failures retain the native second
pass. Occupancy is a multiset: repeated ID indexes are non-unique. Native
fallback allocation uses the captured database prefix, not the proposed format.

Only the inspected generic/DBAPI allocator, lookup, handle reading and secondary
index contract supports detached Apply. Serialized IDs and native ID indexes
must agree. Unknown backend overrides retain an explicit original-method route;
its inventory is never described as a faithful prediction. A fresh complete
comparison precedes detached writes without GTK dispatch between comparison and
the original separate ``DbTxn(batch=True)`` namespace operations. Same-ID
commits and duplicate-pass visits are retained. Signal restoration is in
``finally`` for both the reviewed and original execution paths.

Outcomes distinguish completed namespaces, uncertain failed namespaces,
attempted/returned commits, allocator counters, display rebuild and preference
persistence. No failed batch rollback is assumed. Prefix-only retry owns the
eleven database/preference prefixes through each attempted mutation and refuses
intervening preference edits. Modal choices, pending generators, observers,
complete models and private decisions retire with their original owner/tree.
Native getters, index enumeration/sorting, final model attachment and batch
writes remain synchronous; cooperative cancellation occurs between reads.

Native Statistics occurrence provenance
--------------------------------------

``StatsGramplet`` stages a complete summary and counted occurrences together
under original database and saved/display revision ownership. Its native
Gramplet generator yields in bounded 64-operation/15ms slices; interrupted
nested cursors close and previous complete snapshots survive. Person, Family,
Media and Event add/update/delete/rebuild signals and name-format changes
schedule replacement. Metric identity preserves keyboard selection.

Occurrence records retain exact owner/supporting handles, Name or MediaRef
positions, literal saved values, reference crop/privacy, resolved media paths
and per-record file measurements. Original missing-name component arithmetic,
repeated MediaRefs, preferred displayed Birth dates, disconnected criterion,
four genders and decimal MB remain. Native literal surname-list entries are
distinguished from the quick report's Name group-name count. File-system reads
remain synchronous and require explicit refresh after external file changes.

``StatsOccurrences`` prepares independent tables in bounded GTK idle slices.
Opening requires complete reader preparation and current tree/revision ownership;
it resolves the exact handle before invoking the original editor. Captured
details survive saved changes while stale record actions retire. Tree retirement
erases summaries, paths and every independent reader. Original summary links
and named current-data quick reports remain; no settings format is introduced.

Native Age Stats occurrence provenance
-------------------------------------

``AgeStatsGramplet`` stages all three distributions under original database,
saved/name-display revision and the original three integer option values. Its
native Gramplet generator yields after bounded owner/Event/Family/ChildRef reads;
publication replaces all charts, aggregate statistics and bucket tables together.
Interrupted generators release their nested readers and retain previous results.
Person, Family and Event add/update/delete/rebuild signals all participate in
automatic refresh. Tree retirement clears instance snapshots and independent
occurrence readers; instance settings retain their existing three-value format.

Each counted observation retains exact Person/child and parent handles, selected
Family and first matching ChildRef position, plus the preferred supporting Event
handles and reference positions. Parent-slot selection preserves later-qualifying
replacement independently for maternal and paternal slots; unavailable ChildRefs
never imply Birth relationships. Native valid-date subtraction, non-negative
year counts, five-year overflow grouping and upper-middle median remain intact.
Parent observations and quick-report handle lists retain multiplicity. Bucket
reader rows prepare in bounded slices from captured values; saved-record actions
require current ownership. Record editing remains in the full native editors.

Native reference-order planning
-------------------------------

``SortEvents`` overrides its own Execute callback to prepare a detached complete
review; shared ``ToolManagedWindowBase`` execution remains unchanged. Native
filters run before mutation. Owner/occurrence preparation yields on the GTK
thread, retaining original Person traversal and repeated Family visits. Sort
keys remain ``Sort`` keys; descending remains ascending stable sort followed by
reversal, including equal-key occurrences. Virtual successive owner states
reproduce repeated visits, while full original owner/Event signatures protect
the eventual write. Every reference retains its complete secondary-object data.

Previewed primary Birth/Death indices use the native first-primary-reference
algorithm; Apply calls ``set_birth_death_index()`` after each Person reorder.
The original ``DbTxn(batch=True)`` visit/commit sequence and Undo warning remain.
Signals restore in ``finally`` and writes do not dispatch GTK progress events.
Current review ownership includes original tree lifetime, all saved-record and
display dependencies, filter-definition revision and all five native options.
Table sorting affects inspection only. Retained review data is separate from
action eligibility, so interruption or a finished write does not erase details.

Native Event-type batch review
------------------------------

``ChangeTypes`` keeps GUI ``EventType.set()`` conversion separate from persisted
and CLI ``set_from_xml_str()`` conversion. Matching uses exact ``xml_str()``
equality. A detached review retains exact Event handles and signatures of full
serialised Events; a bounded fresh inventory comparison precedes the GUI write.
Preview reads use native GTK-thread idle slices, with interruption retiring Apply
and retaining the previous complete rows. Saved Event/Place signals, Place display,
type choices and original database lifetime define publication ownership.

Mutation retains ``DbTxn(batch=True)``, the original Undo-history warning and the
``(bool(modified), message)`` result contract, including zero-match and identical
type batches. Signals are disabled inside the entered transaction and restored
in ``finally``. The GUI write does not pump GTK progress events. Saved counts,
post-save rebuild errors and options-persistence errors remain distinct. These
controls do not establish a rollback guarantee for every database backend.

Native relationship result diagnostics
--------------------------------------

``get_all_relationships()`` retains its two-list return contract and native
locale/add-on calculator selection. The base calculator additionally exposes
``get_last_relationship_messages()`` as a detached tuple of diagnostics from
its most recent all-relationships call; a same-Person or missing-Person call
clears it. An overriding calculator can expose that optional accessor without
changing its existing return shape. GUI consumers must not share the mutable
calculator or database across worker threads. Native recursion-limit failures
retain the all-distances list shape as well as their warning.

Relationship cache subscriptions remember the exact database that owns their
keys. Tree replacement releases those keys before reconnecting; disconnection
clears the connection flag so the calculator can be reused safely. Tool-owned
result observers remain separate from the calculator's traversal cache.

Native add-on task drafts
------------------------

I opt a Gramplet into transient research-task state with
``self.gui.register_task_state(self, "myaddon.search", 1)``. I provide
``capture_task_draft(context)`` and ``restore_task_draft(payload, context)``
on the Gramplet logic instance. I return a dictionary of explicitly selected,
non-secret draft values; I never capture credentials, records, GTK objects,
callbacks or database references. The host supports exact ``None``, ``bool``,
64-bit ``int``, finite ``float``, ``str``, ``list`` and string-keyed ``dict``
values, with limits of 4,096 nodes, 64 KiB of value content and 16 nested levels.

I restore controls while blocking my own autosave, execute and database-write
handlers, then unblock them in a ``finally`` clause. I do not reuse ``on_save``,
``on_load``, native tool Execute, option persistence or network operations.
These callbacks execute trusted add-on code in the application process; this
contract is not a sandbox and cannot suppress unknown add-on side effects.

The frozen context contains opaque task and tree-lifetime tokens, the view ID,
navigation type/group and record handle. I treat it as descriptive input.
The host checks the exact live page, database, participant, registration and
schema version before and after callbacks. Each capture, pin and restore
detaches nested values. Failures are contained per participant and logged
without payloads. An absent snapshot leaves controls unchanged.

For a custom view component, I use
``page.register_task_state(owner, "myaddon.component", 1)`` and implement
``task_draft_is_current(owner, page, context)`` returning exactly ``True`` only
while that instance belongs to the view. I retain the returned token and call
``page.unregister_task_state(token)`` when removing the component. Re-registering
the same component and owner invalidates its earlier snapshots. Gramplet
helpers handle native container ownership and removal, including detached
instances; moving to another view requires explicit registration there.

Native chart reader task participation
-------------------------------------

The shared ``FanChartWorkspace`` registers its native reader with the owning
``PageView`` under ``org.gramps.native-chart-reader`` schema 1. The ancestor,
descendant, two-way and Pedigree readers share this registration code. Its
durable guard identifies the live owner/page/widget; temporary root rebuilding
is handled inside the capture/restore callbacks rather than discarding a live
registration.

The payload contains only exact primitive reading state: root/kind,
representation, query, full occurrence identity, expanded text identities and
two viewport positions. Pedigree's extra child/relationship-family identity
dimensions are retained. It does not contain chart records, configuration,
canvas branch commands or credentials. The existing bounded draft contract
applies, including an explicit native message when no snapshot can be captured.

Restore cancels an existing staged read, blocks the representation handler while
setting controls, and resolves selection/expansion only after complete current
publication. Deferred work also checks the exact task token, tree lifetime,
database and root, so same-root pinned tasks cannot share a late restoration.
Tree close clears pending values; destroying a reader unregisters its component
and erases the registration's snapshots.

Native importer review analyzers
--------------------------------

An importer can optionally register a read-only analyzer with
``plg.import_analyser = "analyse_import"``. The plugin manager passes this
function to the import review for the format actually selected by the user,
including an explicit format override. Existing importers and add-ons need no
changes; without the capability, Gramps reports ``Not assessed`` and continues
to use the existing importer.

An importer without an analyzer can provide a translated explanation with
``plg.import_analysis_unavailable_reason``. Gramps displays it immediately
below ``Not assessed``. Use this for format-specific constraints; the review
does not infer content findings from the explanation. Omit it when the generic
``Not assessed`` guidance is sufficient.

The analyzer accepts a binary stream positioned at the beginning of the local
file, ``ImportAnalysisLimits`` and a cancellation callback, and returns an
``ImportAnalysis``. It must not receive or access a database, GUI ``User``
object, destination path or importer function. It must not change the file,
resolve media paths, fetch resources or invoke the importer. Analysis code runs
in the Gramps process and is trusted add-on code; this API is not a sandbox.

Each result category states whether its assessment is complete, incomplete or
not assessed. A complete zero count is different from a scan stopped by a
limit, parser error or cancellation. Reports should state their scope and
limitations, bound findings, and leave unsupported categories explicitly not
assessed. The built-in Gramps XML analyzer counts current-schema primary records
in plain or gzip files. The GEDCOM analyzer counts recognized top-level record
types and flags unknown top-level tags; it does not claim nested extension or
field-level compatibility. It reports repeated top-level cross-reference IDs
within the input only; it does not match records against the destination tree
or infer genealogical duplicates. Import still runs once through the registered
function after the user's review; the analyzer does not preview by importing
into a database.

For a ``ToolManagedWindowBase`` subclass, I provide the same capture/restore
methods and call ``self.register_task_state("myaddon.tool", 1)`` after the
window is open. Its registration belongs to the originating task and expires
when that window closes. It is not cloned into another pinned task. Native
view state hooks remain independent, so existing overrides need no changes.

Windows GTK test runs
---------------------

For family GEDCOM ``FACT`` compatibility, I keep the complete existing
``__family_even`` route for event details and ambiguous structures. The
attribute route requires the expected FACT level, one non-empty direct
``TYPE`` and only representable notes/citations. Citation and inline-note
subtrees retain their ownership; descendants of TYPE, a possible note
reference or the legacy Description note marker conservatively use the event
route. No temporary database event is needed to classify a fact.

``Lexer.is_attribute_fact`` inspects the chronological buffer and then the
existing character reader with diagnostics suppressed. It restores the exact
text-stream position in ``finally`` without changing lexer counters, buffers
or progress. Readers retain normal diagnostic behaviour by default. The
focused fictional cases are in
``gramps/plugins/importer/test/importgedcom_family_fact_test.py``.

On Windows, PyGObject needs the GTK runtime DLLs and GI typelibs on the process
search paths. I use an isolated x64 environment at ``.venv-gtk\env`` rather
than registering GTK or changing the system ``PATH``. The repository runner
sets those paths only for the test process and checks for Black before running
the selected unittest module:

.. code-block:: powershell

   .\scripts\run-gtk-tests.ps1 -TestModule gramps.gui.fs.test.review_test
   .\scripts\run-gtk-tests.ps1 -BlackCheck `
       -PythonFile gramps/gui/fs/fs_import/importer.py `
       -TestModule gramps.gui.fs.test.review_test

The runner expects a built resource tree at ``build/share``. During local
preview work, I can pass ``-ResourcePath build/native-preview/share``. The
``gui`` optional dependency includes PyGObject and pycairo; the ``testing``
extra includes Black and mypy.
