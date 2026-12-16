Desktop 7 workflow coverage
===========================

This is the regression map for the native GTK edition, not a claim that every
screen has been redesigned, every path has been exercised or every add-on has
been audited. The test names below are module basenames in ``gramps``. They
identify reproducible checks rather than relying on an old completion status.
Use an isolated profile and fictional trees as described in the developer guide.

Design choices
--------------

The tree manager separates creation and file recovery from operations on a
selected tree. The research desk and configurable widget pane share the
existing dashboard. Views can be pinned without storing names or searches.
The native section menu follows live tab labels and rechecks its destination
after extension changes. For a narrow window the provider list becomes a
selector; the source catalogue and the report browser stack above details.
These workflows target better keyboard and large-text access. They do not
establish WCAG AAA conformance or authenticated provider coverage.

The Research sidebar groups installed views and the existing menu actions.
``workspace_test`` checks activation with a fictional add-on, reuse of a view
index, disabled backup actions, keyboard focus and clearing text when a tree
closes. The sidebar is not a second command dispatcher. Add-on IDs continue
to identify pins; names and search terms are not stored in the pin list.
``recordsearch_test`` checks permission withdrawal on a lost archive selection
and distinguishes it from choosing an unrestricted search explicitly.

Native editors, configurable views and third-party extensions use GTK 3 and
the existing Gramps object model. Retaining those interfaces lets a researcher
switch views or review an existing tree without a database conversion, network
service or second copy of the records. The shared workspace supplies keyboard
navigation and presentation. Editors and plug-ins retain responsibility for
record validation, permissions and their own controls.

The storage check is a separate read-only operation. It returns a small set of
outcomes to GTK; it cannot authorise a write or a schema upgrade. A transaction
completion observer distinguishes persistence from a subsequent UI refresh.
Report output is staged separately from the prior document. No remote service
is required for these operations.

Workflow contracts
------------------

1. **Start and tree manager.** ``dbman_test`` and ``clidbman_test`` exercise
   cancellation, changed selection, missing files, read-only access and
   refusing an upgrade. ``TreeRemovalRecoveryTest`` covers stale tree names,
   replacement archives, unidentified folders and recovery after the final
   directory removal fails. A storage result is not a restore test.
   ``RecentFilesAtomicSaveTest`` holds a reader open and checks interrupted
   saves, competing replacements and first creation. ``ConfigurationDataTest``
   checks persisted switches, malformed add-on rows and legacy migration.
   It also simulates an interrupted Windows replacement with and without
   another writer, and checks that an unrelated recovery file survives.
   ``utils_test`` and ``mergeworkspace_test`` cover monitor loss, negative
   coordinates, invalid Windows positions and preserving saved dialog positions
   when the desktop cannot report a usable display.
   ``workspace_test`` also checks that a form cannot return a similarly
   named control from another top-level object in the same builder.
   ``NavigationLifetimeTest`` covers tree closure during a visit, direct
   replacement, stale notifications and duplicate progress subscriptions.
   ``aio/test/startup_test.py`` covers the Windows instance lock, pinned
   runtime inputs, package collisions and local library integrity. Exercise
   first launch separately, including failure to save initial settings.
2. **Research desk.** ``research_test`` and ``researchplan_test`` distinguish
   gaps in recorded evidence from identity conclusions and limit what leaves
   the local workspace in a shareable brief. ``recordworkspace_test`` covers
   the local scan limit, optional whole-tree scan, exact ranking, incomplete
   results, cursor cancellation, revised briefs and late chooser responses.
   File cases cover interrupted writes, competing changes, hard links and
   refusal to write inside the current tree. The worklist is not redacted.
3. **People and record lists.** ``sidebarfilter_test`` covers the eleven native
   sidebar forms, including reset labelling, wrapping status text and restoring
   unfinished input without applying a filter. ``workspace_test`` covers saved
   column and sort identities.
   ``person_rules_test`` distinguishes an empty primary birth or death
   reference from a real event withheld by a filtered database.
4. **Person.** ``personworkspace_test`` checks timeline roles, missing records
   and multiple families. ``name_test`` compares live and raw rendering of
   names, punctuation, initials, Unicode and invalid substitutions.
5. **Family and relationships.** ``familyrelationships_test`` and
   ``relview_test`` cover cancellation and staging in the intended family.
   ``tools_test`` checks that duplicate removal retains family order.
   ``person_rules_test`` exercises a 1,201-person synthetic cycle with a
   shorter alternative path, blank child links and both generation limits.
   ``family_referenced_handles_test`` distinguishes preserving an incomplete
   link from using it as a lookup key. ``date_test`` covers partial numeric
   constructors, tuple input and copying qualified dates without aliasing.
6. **Trees and charts.** ``workspace_test`` exercises sidebar and registered
   chart names, six layout targets and rejection after a reentrant switch of
   tree or view. It also covers hidden-sidebar dispatch, existing shortcut
   assignments, literal add-on titles and bounded toolbar replacement across
   100 switches. ``personworkspace_test`` exercises generation jumps, keyboard
   focus, stale targets and selection across the six layouts. A fictional
   145-level branch exercises a far-edge overview click, zoom, directional
   navigation, search across list pages, generation limits and closing a
   tree. The coordinate checks cover a two-million-unit logical surface,
   not a two-million-person database.
   ``fanchart_test`` checks independent chart data slots;
   ``graphdoc_test`` checks rendering and output failure. ``ChartOptionsTest``
   checks fill depths when the generation limit shrinks or grows. These are not screen
   reader or keyboard traversal tests of every chart.
7. **Evidence.** ``evidenceworkspace_test`` separates pending and empty search
   states. ``recordworkspace_test`` covers shared citation attachment, retry,
   rollback and undo, without duplicating the original source.
   ``EvidenceProjectionTest`` checks visible source IDs, nested details,
   cursor and iterator access, backlinks, note destinations, enclosing places,
   stale links and event positions in a disposable SQLite tree. Selection
   cases exercise missing IDs in nine record types, a hidden Home Person,
   nested note references, cached originals and the separate removal of
   birth, death and other event references.
8. **Events and timelines.** ``personworkspace_test``, ``event_rules_test``
   and ``recordworkspace_test`` cover participant roles, filtering, qualified
   dates and preserving the historical context when opening a place.
   ``grampslocale_test`` checks exact regional parser selection and fallback
   to the first two characters of the requested calendar code. Windows
   cases cover Microsoft and POSIX names, independent calendar, message and
   sorting preferences, missing CRT locales, runtime-only DLL selection,
   wide catalogue paths and UTF-8 message encoding.
9. **Sources, citations and repositories.** ``recordworkspace_test`` covers
   reuse versus creation; ``repository_rules_test`` covers filters.
   ``tools_test`` distinguishes a short handle from a legacy media citation.
10. **Media.** ``medialibrary_test``, ``gallerytab_test`` and
    ``mediamanager_test`` exercise grid and list selection, gallery links and
    media maintenance. A failed refresh must not delete a committed copy.
    ``SourceMediaRepairTest`` distinguishes unavailable files from missing
    ones and checks restored files, escaped paths and filtered citations.
    ``MediaLibraryTest`` also covers an absent cache, a reader during a
    failed render, a blocked cache path, missing output and narrow scans.
    ``file_test`` checks MIME dispatch and Windows registry handle cleanup.
11. **Notes, attributes, links and tags.** ``notedock_test``, ``tags_test``
    and ``styledtext_test`` cover draft formatting, metadata, links, undo and
    tag behaviour. Integration-origin restrictions are separate from tags.
    Appending one styled note twice, joining an iterator, splitting repeated
    separators and reloading links must leave the original ranges intact.
    ``grampstype_test`` checks the underlying code and label conversions
    across custom, standard and retired type values.
12. **Places and geography.** ``recordworkspace_test`` and ``placeselection_test``
    cover historical names, parents, pinned map targets, missing choices and
    retries. They do not establish live geocoding availability.
13. **DNA.** ``dnamatchmodel_test``, ``dnasegmentembedlist_test``,
    ``recordworkspace_test`` and ``dna_xml_export_test`` cover match labels,
    segment assemblies, zero measurements, evidence ownership and interchange.
14. **Duplicate review and merge.** ``finddupes_test``, ``mergeworkspace_test``
    and ``merge_test`` exercise choices, cancellation, undo and merged IDs.
    Reference cases cover shared and cyclic citation paths, repeated links,
    privacy, distinct crop rectangles and repository call numbers.
    ``TreeDifferenceTest`` covers ordered matching, field symmetry, free-text
    and structured dates, opt-in DNA comparison and disposable import lifetime.
    The CLI comparison cases need the CliMerge and ExportRaw add-ons.
15. **Reports, books and publishing.** ``reportpreview_test``, ``bookworkspace_test``
    and ``reports_test`` cover output options, native report identity and
    calendar selectors. Check rendered pages separately from return codes.
    ``EvidenceAttachmentTest`` covers long bibliography labels, duplicate
    references, live add-on reordering and page-only comparison.
    ``HtmlReportTest`` covers 1,500 nested elements, reused fragments,
    cycles, indentation and editable HTML and XHTML headers. The chooser
    cases in ``reportpresets_test`` exercise real GTK entries and buttons
    with a simulated modal response, including a missing drive root,
    cancelled and stale choices, empty extensions, multi-part suffixes and
    replacement of translated choices. They do not write to a network drive.
16. **Tools.** ``removeunused_test`` checks stale selections and protected
    records. ``tools_test`` exercises generated repair cases and checks
    idempotence of the citation and duplicate-link repairs.
17. **Import.** ``import_safety_test``, ``imports_test`` and ``clidbman_test``
    cover package analysis, format handling, binary streams and cleanup.
    ``ImportFileValidationTest`` checks the destination from the undo warning
    through review, progress and activity callbacks, including cancellation,
    nested commands, file replacement and changes of tree or revision.
    ``SeparateTreeImportTest`` checks login, destination setup, late source
    changes and retention of an already created tree when import stops.
    ``importvcard_test`` covers unavailable dates, including invalid leap days.
    Inspect the import result separately from any provider matching decision.
18. **Export and backup.** ``exportreview_test``, ``exportgedcom_test`` and
    ``quickbackup_test`` cover scope, privacy controls, media selection,
    output replacement, incomplete writes and pending file chooser callbacks.
    In Modern and Classic, an idle callback changes the filename during
    progress redraw. Tests check refusal, a fresh confirmation on retry,
    single use, re-entry and the filename reported after a writer callback.
    Separate fixtures change the tree, revision, options, format, an existing
    file and a filter with an identical label. A calculated preview from
    one SQLite tree cannot supply another tree's export.
    Service-copy cases exercise private, living and visible people, header
    omission, absolute media paths, stale revisions and existing destinations.
    ``EvidenceProjectionTest`` checks proxy construction failure, nested
    restoration and switching or closing a tree. ``PortableGedcomTest``
    checks failed writes, failed backup rotation, detached and changing DNA
    views, filtered bookmarks, ordinary media links, gzip and stdout. A
    simulated replacement failure is not a power-loss recovery test.
    Nested living, privacy and selection cases compare written objects with
    bookmark targets and surname maps in ordinary XML, native packages and
    the recovery copies accompanying GEDCOM and ZIP output.
19. **Integrations.** ``lifecycle_test``, ``viewmanager_fs_test`` and the
    separate ``test_familysearch_sync_schema`` suite exercise session changes,
    transactional linkage and schema compatibility without live credentials.
    ``gen/utils/test/recordsearch_test`` and ``gui/test/recordsearch_test``
    exercise fictional responses, consent withdrawal, stale delivery, anonymous
    browsing, scoped review and SQLite citation rollback, undo and redo.
    ``SearchReviewTest`` and ``EvidenceAttachmentTest`` exercise later edits
    during duplicate and target lookups. ``CatalogueTest`` covers filtering
    already cited results, unreadable references and comparing participants
    without offering duplicate citations for the same document.
    The page queue checks keyboard focus at exhaustion, returning to a
    filtered parent, stale controls during a chart notification, journal
    failure and a successful decision followed by a failed refresh. The
    SQLite fixture changes the revision during capture and during review.
    The review fixture requests a 320 by 340 window and measures the
    actual viewport after layout. The entire result or reset control must
    fit inside it, including when panel borders and margins shift the
    content origin. A later focus change to the form cancels the reveal.
    Settings search also exercises nested viewports. The separate
    off-screen review sample measures 20 transitions at widths of 320,
    440, 560 and 1,180 pixels, including right-to-left text at 200%.
    These checks do not test spoken output or certify accessibility.
    They also check separate participant requests, cancellation, return to
    a listing without retransmission, witness roles, duplicate translated
    locators, mismatched records, multiple event places, signed ordering,
    archive exclusion, separate birth, marriage and death forms, and
    untrusted transcription fragments. Transcription fixtures check all
    three directory levels, parent changes, filter echoes, page identity,
    local text search, return from a later page, cancellation and citation undo.
    WikiTree fixtures cover exact profile IDs, consent, privacy and living
    flags, single groups, bounded ancestor and descendant searches,
    cancellation, mismatched anchors, inaccessible paths and private citation
    undo. No live relative was requested. Genealogy Online fixtures cover
    header-only token use, an optional publication list, duplicate IDs,
    repeated titles, incomplete pages, late replies and a changed token.
    A choice must not submit the old ID or transfer earlier approval.
    A 101-match fixture exercises three pages from a single intercepted
    download, rejected private records, invalid page numbers, cancellation
    and a duplicate ID at the end. GTK checks direct jumps, a changed local
    file, a retired token and private citation undo on a later page.
    Open Archives fixtures keep document dates out of personal facts and
    refuse a different echoed match query. Other cases cover named-page
    searches, local filtering, non-clickable file references, refused
    downloads, withdrawal and undo. They do not prove
    provider approval or a successful authenticated download. ``hints_test``
    and ``hintscreening_test`` cover unreadable policies, retained rejections,
    bounded queue pages, worker delivery, local filters and account changes.
    ``personworkspace_test`` checks that stale pages cannot add chart badges.
    Trove, Europeana, DPLA and National Archives cases exercise masked key entry,
    service changes, header isolation, rejection and echo handling, cursor
    loops, provenance and private citation undo. They use fictional replies
    without an account or a live provider key.
    DPLA fixtures check the header-only route, flattened title, holding
    institution, page boundaries and fixed-host item links. Group review
    exercises selection limits, retired approvals, large text in both
    reading directions, duplicate documents, transaction rollback and undo.
    Gallica cases cover bounded SRU XML, one-based positions, missing parser,
    ARK ambiguity, shared quotas, changing search indexes and undoable private
    evidence. A fictional live query returned an empty page. Populated pages
    and rate-limit replies use synthetic fixtures, not real records.
    Archives Portal Europe fixtures check v5 POST fields, per-operation
    consent, shared throttling, separate EAC-CPF and EAD references, person
    versus organisation names, short pages, invalid selections, private
    grouped citations and undo. A public version check is not evidence of
    authenticated record access. ``CatalogueTest.test_native_tab_order``
    uses GTK key events in a focused window for Gallica, both portal
    selectors, both Geni forms, FreeBMD and GEDCOM, with 26 px text, both reading directions
    and forward/reverse traversal. This does not test physical keys or speech
    output.
    Local GEDCOM tests cover name matching, ambiguous and restricted records,
    file replacement, incomplete downloads after the first page, cancellation,
    eligible matches across page boundaries, retired approvals, saved decisions,
    private citation creation and undo without a network or full tree import.
    Shared-year checks distinguish birth from death, primary events from
    witness roles, aliases from separate records and unknown or disputed
    years from single-year intervals. The GTK review switches back to all
    namesakes before checking a changed file.
    Family context tests cover reciprocal links across the first 50 results,
    a downloaded publication fixture, private families, child references and
    names, challenged links, swapped roles, disabled screening, citation
    identity after filtering and undo. A separate year match on a namesake
    cannot supply the missing relative. These checks use fictional records.
    Whole-file cases distinguish the exact-name list from a separate list
    requiring both a year and a relative on the same differently named
    person. They cover an empty initial list, aliases, duplicate private
    child references, late matches, explicit typed terms, disabled options,
    changed files, rejection, reopening and private citation undo. The GTK
    fixture dispatches Tab and Shift+Tab to a focused window and checks
    all four group buttons and accessible names in both reading directions.
    A continuously pending high-idle source exercises delivery of completed
    comparisons. The Research Desk fixture checks immediate focus retention
    through successive refreshes and query removal on a direct tree change.
    Directory tests combine task and hostname filters, check key requirements,
    verify preview retirement and return keyboard focus on reset. The Linux
    AT-SPI check edits the filter and reads the count and actions.
    FreeBMD cases use constructed UTF-8 downloads, not a live account. They
    exercise file limits, duplicate rows, column roles, plain-text preview,
    stale callbacks, decision scope and private citation undo. The GTK unit
    cases substitute a chooser; they are not native file manager tests.
    ``test_zoomed_actions_keep_labels_and_keyboard_targets`` checks wrapping,
    focusability and minimum height for import, export and attribution
    controls at 26 px within a 320 px minimum-width budget.
    ``recordhints_test`` covers the FamilySearch deployment, account, link,
    redirect and tree boundaries using a simulated transport. Fictional
    duplicate profiles exercise the separate permission, candidate ID,
    restricted fields, cancellation and remote tree changes. Widget cases
    cover discarded links and a reversible comparison filter. The directory
    checks do not establish account access or completed website transfers.
    ``policy_test``, ``lifecycle_test`` and ``workspace_test`` also exercise
    website-write refusal, ambiguous creation replies, intercepted timeouts,
    changed accounts, local edits, file substitution and local rollback.
    Fictional SQLite and GTK cases cover both parent slots, non-biological
    roles, excluded relative groups, public attachments, note identity,
    alternate names and separate event dates, descriptions and places.
    The review test changes the allocated width and checks the action row,
    accessible date description and retained choices. It does not establish
    screen-reader compatibility or successful writes to a live account.
    Family Echo cases inspect a fictional GEDCOM projection, one-shot consent,
    rejected links and stale selection using an intercepted transport only.
    GEDBAS tests exercise a key-only multipart file list, publication of a
    screened branch, database and account changes during review, missing or
    changed revisions, exact file-number confirmation and a truncated reply.
    The GTK fixture checks forward and backward focus using synthetic focus
    events, clears keys on hiding the panel and rejects late replies. The
    accessibility-bus fixture edits a title and opens only the local preview.
    These tests do not publish to a provider or establish account eligibility.
20. **Add-ons.** ``registration_test``, ``plugincatalogue_test``, ``windows_test``,
    ``requirements_test`` and ``pypi_test`` cover local review without execution,
    catalogue validation, linked requirements, update rollback, shared module
    reloads and recovery. Installation is a separate trust decision.
21. **Preferences and view configuration.** ``config_test``, ``name_test`` and
    ``workspace_test`` cover literal settings, duplicate options, format
    preview, keyboard assignments, colour choices, text scale and reflow.
22. **History, clipboard and recovery.** ``clipboard_test``, ``taskstate_test``
    and ``db_undo_and_signals_test`` separate clipboard actions, task state and
    database undo. Test recovery from a backup on a disposable tree.
    ``callback_test`` covers self-disconnection, late subscription, nested
    cancellation and invalid argument diagnostics without argument values.
    ``StorageContractTest`` checks both serialisers, field collisions, Unicode,
    numeric boundaries, the owner envelope and mismatched types. The SQLite
    history tests reject a mismatched handle before any write and check
    rollback, redo and a stale journal after another connection edits a row.
    ``HistoryIsolationTest`` exercises Undo and Redo before opening, after
    closure and on reopening, plus invalid object and schema counts.
23. **Help, diagnostics and automation.** ``workspace_test``,
    ``errorreportassistant_test`` and ``argparser_test`` cover discoverable
    shortcuts, redacted diagnostics and CLI arguments. They do not grant
    external automation clients permission to operate a tree.

Additional compatibility checks
-------------------------------

Run ``python -m unittest discover -s test -p '*_test.py'`` with an isolated
profile for the cross-record rollback/reopen, Berkeley environment and legacy
blob conversion checks. The latter compares the ten v20 object types after
JSON conversion and the subsequent Person upgrade. These checks do not open
a tree by name. ``python po/test/po_test.py`` checks duplicate, conflicting,
missing and obsolete entries and skipped production messages. The Linux job
also extracts a temporary catalogue and checks GTK context and file coverage.

``user_test`` in the CLI and GUI packages covers default choices, progress,
cancel and error paths. For keyboard and text scaling checks, exercise both
reading directions at 13 and 26 pixel text sizes, with long prompts at narrow
widths. Check that the last line can be reached by scrolling, action labels
wrap, focus starts on the intended response and cancellation remains available.
An allocation or accessible name alone does not establish spoken output.

``HistoryIsolationTest`` uses a registered collation with a quoted name
for all seven sorted handle queries. It also compares sole-parent families
with matching surnames under a reverse ordering. The selected collation
must apply to both surname and given name without changing stored names.

The add-on fixtures distinguish failed downloads from an empty catalogue,
check that review does not call the registrar and reject stale replies after
closing the page. They interrupt a late file replacement and check the prior
registration and newly added files. A separate fixture checks the effect of
an unavailable dependency before publication and one with an importable but
outdated alias. These checks do not simulate a power failure or run third-party
installers. Report fixtures cover absent citation formatters and the contents
of renderer diagnostics as well as failed output replacement.

``HistoryIsolationTest`` covers branches, aborted and committed batches,
invalid journal entries, snapshot release, two classes sharing handles,
and the absence of writes to unchanged links. ``DatabaseLockRemovalTest``
edits one record through a second SQLite connection and confirms that a
conflicting Undo rolls back preceding changes. ``GraphdocRenderingTest``
checks a non-ASCII application path. ``cli_test`` uses a missing destination
to verify a non-zero exit and no subsequent export.

``RevisionArchiveTest`` uses GNU RCS, its diff utility and the native XML
plug-ins to create two revisions and extract the first into a disposable
SQLite tree. Separate failure cases cover malformed log dates, stale XML,
cancelled saves and failed exports. ``SavedOptionsTest`` covers interrupted
replacement, two concurrent settings readers and incomplete XML. ``file_test``
exercises both UTF-8 and UTF-16 local readers. A GEDCOM regression nests two
writers to distinguish person-specific adoption links.

The GTK clipboard tests separate same-application record targets from plain
text, verify complete rows before delivery, and reject old reorder tokens.
``gallerytab_test`` checks that a local URI reaches the media transaction
without native record decoding. The media assistant tests switch away from
the captured tree. The display probe checks actual GTK availability rather
than assuming that an X11 environment variable represents a usable display.

The desktop compatibility workflow runs the two plug-in directory-link tests,
three standalone storage tests and five legacy imports on Linux. It also
exercises callback dispatch, regional parser selection and ICU collation
with the system ICU bindings. It treats skips as incomplete coverage. A
Windows account without directory-link rights must not be elevated to make
the tests pass.

``LegacyConversionTest`` exercises a standalone source, pre-existing SQLite
files and journals, concurrent changes, interrupted publication, historical
format flags, restricted value decoding and backup integrity. ``UpgradeReopenTest``
checks that the desktop asks once, backs up once and stops if conversion makes
no progress. The five Berkeley fixtures also compare every original file except
the backend selector byte for byte before reopening without upgrade permission.
On Windows, the five archived-tree cases skip only when neither binding is
installed. A present but broken module must fail. In a disposable Setup
installation use its own interpreter, ``gramps.plugins.test.imports_test``
and the matching checkout's fictional ``data/tests`` as ``TEST_DIR``.
Exercise the 3.4.5, 4.1.3, 4.2.8, 5.0.1bsd and 5.1.2bsd archives as well as
``BerkeleyEnvironmentTest.test_environment_transactions``. A successful
environment open alone is not evidence of a successful conversion. Check
that the binding loads from the installed runtime, not the build machine.

For an actual upgrade, close all writers and make an independent backup first.
Use a host with Berkeley DB support and enough free space for both the original
and the staged tree on a filesystem supporting hard links. The desktop writes
a separate verified ZIP before upgrading. The converter does not remove the
original Berkeley files. Do not mix them with a newer SQLite tree for recovery;
restore a complete original archive into a separate directory instead. If the
converter finds a lock, SQLite file or journal, investigate it before retrying.

``LookupCacheTest`` checks bounded recency, iteration, release and same-handle
records of different types. ``VerificationMarkTest`` uses distinct mock database
owners and two editors of the same disposable mark file. ``StorageContractTest``
checks both metadata representations and rejects incomplete legacy records.

The Linux compatibility job also runs a separate command palette under Xvfb
and a private D-Bus session. An AT-SPI client locates that process, reads two
fictional command labels, edits the search field and observes the result count
change. This tests an accessibility interface, not spoken output or every
control on other platforms.

Defensive review boundaries
---------------------------

Use the `OWASP Top 10:2025 <https://owasp.org/Top10/2025/>`_ as a set of
review questions, not a certification scheme for this native application.
Exercise integrations with simulated responses, never a real account. The
following examples identify the local controls and the limits of each check.

* **A01, access.** ``dbman_test`` checks read-only opening and changed tree
  selection. Export privacy and operating-system permissions are separate.
* **A02, configuration.** ``config_test`` and ``file_test`` exercise literal
  settings, malformed files and local XML declaration rejection. User-selected
  add-on directories are not a sandbox.
* **A03, dependencies.** ``registration_test`` and ``pypi_test`` reject
  ambiguous catalogue entries and missing or incorrect wheel digests. A valid
  registration is executable code, not proof of publisher identity.
* **A04, protected transfers.** ``credentials_test`` and ``file_test`` reject
  remote cleartext and redirect downgrades. A file digest is not encryption.
* **A05, input.** ``import_safety_test`` rejects unsafe package paths before
  extraction. ``HistoryIsolationTest`` exercises quoted collation names. Check
  each backend's dynamic identifiers separately from bound record values.
* **A06, workflow design.** ``TreeRemovalRecoveryTest`` binds confirmation to
  a selection and distinguishes incomplete deletion from a failed recent-list
  refresh. It does not simulate an adversary replacing files concurrently.
* **A07, identity.** ``credentials_test`` checks logout, account changes and
  consent across asynchronous requests. No live login is required or implied.
* **A08, data integrity.** ``LegacyConversionTest`` and ``SavedOptionsTest``
  cover backup validation, concurrent writes and interrupted publication.
* **A09, diagnostics.** ``errorreportassistant_test`` checks redacted report
  copying. ``credentials_test`` checks that token errors are not logged.
* **A10, exceptions.** ``exportreview_test`` and ``TreeDifferenceTest`` check
  cancellation, retry and failure paths including temporary resource ownership.

Limits of the checks
--------------------

Use `WCAG 2.2 <https://www.w3.org/TR/WCAG22/>`_ as the accessibility target
and `WCAG2ICT <https://www.w3.org/TR/wcag2ict-22/>`_ for non-web context.
``workspace_test`` checks specific text/background pairs, keyboard return,
accessible command search and focus after a toolbar rebuild. Check controls
in their actual native themes, including inactive, focused and selected states.

Evaluate text contrast, focus visibility, sizing, motion, keyboard access and
reflow with the selected GTK theme. The automated checks use specific colour
pairs and widgets. They do not establish WCAG AAA conformance, assistive
technology announcements, translation fit or coverage of custom views. Test
high zoom, right-to-left text, keyboard-only use and screen readers separately
before making any conformance claim.

Static checks are not a security certification. Trusted script and add-on
execution, legacy serialisation, XML consumers, external services, installer
provenance and backend-specific queries remain distinct review boundaries.
Do not load unknown binaries, add-ons, pickled records or personal profiles to
exercise them. Retain separate records of platform skips, renderer checks,
profile-preservation evidence and the hashes of the actual delivered packages.

Family tree chart controls
--------------------------

Choose **Edit → Set Home Person** on your own record to establish the reference
for relationships. The chart respects explicit navigation. With no active person
it starts from Home Person; **Charts and Reports → Start from Home Person**
returns there. Without a Home Person the starting record is the reference.

Horizontal starts with ancestors on the right. Reverse it, put ancestors above
or below, or choose Fan or List. **All ancestor levels** follows recorded parent
families until no new people remain. A shared ancestor has one card at the
nearest level, with connections preserved. Dashed lines indicate other or
unspecified parent links. Use List for the recorded types of individual links.

The selection highlights a shortest discovery path from the starting person.
It does not replace the relationship to Home Person. Check the twelve-level
cycle, partners and children in ``personworkspace_test``. In narrow windows
open the chart controls from the menu beside the person chooser. The name
filter can be combined with recorded links, hints and deferred reviews, or
the exact name matches from **Compare tree…**. The latter uses a local file,
not an online matching API. The two ``recordsearch_test`` modules cover
alias deduplication, restricted records, invalid trailers, file substitution,
changing branches during a read and a review with no network request.
The chart shortlist is compared with an independent file selection, including
alternative names, no exact result, a missing clue, cancellation and file
replacement. The GTK case checks separate activation of other names and
withdrawal of citation approval after a change to date screening.

Below 80% cards retain names, relationships and available research indicators.
Zoom in for lifespans, then places and sources; at 120% these details extend
to distant generations. Select a person to inspect the record. Web link counts
and a stored FamilySearch link are distinct from suggestions. Review badges use
the existing local page of at most 100 account-scoped entries, not a complete
provider search. Missing badges do not imply no matches. No external Smart
Matches or Discoveries are fetched by the chart.

The **Records** tab opens a blank Open Archives match form for the selected
card. It shares the catalogue methods, local comparison and private citation
transaction with Connections. No search starts on selection. Expanding or
restoring the inspector retains the review; changing cards, leaving Records
or closing the tree retires the form. Catalogue deferrals use a separate local
page of up to 100 recent references for visible people, not a FamilySearch
session. The card shows a reminder, not a stored copy of a result. Reopening
the same result clears that deferral. A different version has a new identity.

The chart review fixture verifies the cited person differs from the active
navigation person, undo removes the citation and a late reply is discarded.
Open Archives fixtures cover direct participant lookup and rejection of
unrelated hosts and mismatched IDs. Geni fixtures cover partial, approximate,
invalid and changed event dates. These do not establish authenticated access.

The chart menu includes native reports and installed chart add-ons. Tree Mapper
opens all known places in the database when the Geography view is available;
it is not restricted to the displayed branch.

Research desk and provider checks — 15 December 2026
---------------------------------------------------

The modern Research Desk groups questions and assistant, saved searches,
hints and evidence coverage into scrollable sections. The section survives
same-tree refreshes. A draggable divider separates the original widgets.
The isolated workspace runs passed 314 tests. GTK font and icon warnings
remain; this is not a visual or assistive-technology conformance result.

Fictional queries returned parseable zero-result pages for Open Archives
match, name and transcription searches, WikiTree name search, UK Discovery,
Internet Archive, DigitalNZ, Papers Past, Riksarkivet and Gallica. A separate
Open Archives query included event place, birthplace and role. Empty pages do
not test real result parsing. Library of Congress and Finna returned 403.
Genealogy Online returned a verification challenge (429). Without a token,
Geni returned 401 for a profile and 400 for a fictional name search. These
are refusals, not live results. No personal data or account credentials were used.

An anonymous Open Archives run also read 24 transcription archives, ten
collections in one archive and 16 inventories in one collection. Fictional
birth, marriage, death, excluded-archive and filtered transcription searches
returned zero results. The fictional missing page returned a not-found error.
These checks do not establish filter accuracy or positive live record reads.
Positive records and page text were tested with fictional responses only.

The page reader test checks the selected line against the visible text
rectangle after layout, rather than treating a selection as evidence that
the reader scrolled. A separate hidden GTK run exercised a 2,000-item
inventory list and a 130,011-character fictional transcript. The final
match was visible at widths of 320, 440, 560 and 1,180 pixels, including
right-to-left layout at 200% text. These samples do not cover all fonts,
locales, input devices or assistive technologies.

The post-repair run passed 256 overlapping search, Connections, chart,
Research Desk and hint tests. It includes matching profile IDs and URLs,
withholding duplicate or private candidates, clearing tokens and consent,
and explicit private citation creation. The chart's cached reference person
no longer shadows the inherited Home action. Provider navigation was tested
with a fictional SQLite tree and no account sign-in. Directory entries,
manual file transfers and links do not count as authenticated integrations.

Off-screen GTK previews of Accounts, Services, Record search, Hints and the
FamilySearch card showed no horizontal scroll excess at 1100 px with 125%
text, 420 px with 140% text and 540 px with 200% text. The 420 px baseline
had 146 px excess and low-contrast text on the dark search tab. These
English fixtures do not certify screen-reader, translation or AAA coverage.
