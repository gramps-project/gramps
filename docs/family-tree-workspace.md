# Explore a family in Gramps

## Find a view or chart

In the modern workspace, select the view title in the top bar on wide
windows. **Ctrl+Shift+K** opens the same list when the shortcut is available,
even with navigation hidden. Search by category, view name or layout. Press
**Down** to browse, **Enter** to open the first available result in the
search field or **Escape** to cancel. If you use another sidebar, it stays
selected. The broader command search includes these destinations too.
Neither search requires a provider account.

In the **Research** sidebar, type **Family tree** into **Find**. The results
include installed views and tools grouped by category. Type several words in
any order to narrow the list. To browse without typing, choose **Browse all
views and tools** beside the search field. Press **Down** or **Enter** to focus
the first available result. Press **Enter** on a result to open it. **Up** from
the first available result returns to the field. **Escape** brings back your
shortcuts. Use the star beside the current view to pin it. This finder does
not search your family records, start a provider request or save your query.

**Family tree** and **Family focus** open the same chart. The arrow beside
**Family tree** also lists all six layouts, the installed charts and reports.
Search for **horizontal right**, **horizontal left**, **vertical above**,
**vertical below**, **ancestor fan** or **relationship list** to change the
layout directly. **Tree Mapper** opens the installed view of all known places,
not just the selected branch. Map services may contact their providers.

## Explore the branch

Open **Family tree** and choose a starting person. The horizontal view puts
parents to the right of the starting person and grandparents farther right.
Partners occupy the starting generation and
children the following generation. Choose ancestors left or right, above or
below the starting person, open an ancestor fan, or read relationships in a list.
**All ancestor levels** follows the recorded depth of this branch. The
starting person and the saved Home Person need not be the same person.

The house button at the foot of the chart returns focus to **this branch's
starting person**. It does not change the saved Home Person. **Jump to**
lists the displayed generations with their person counts. It focuses the
first visible person in the chosen generation. When you inspect a relative,
the menu also lists each step of the highlighted path. Choose a step to put
keyboard focus there. Your current inspector and zoom remain unchanged.
With focus on a card or list entry, **Home** goes to the start and **End**
goes to the farthest displayed ancestor level. Press **Enter** to inspect
the focused person. Changing the generation limit rebuilds the choices.

**Overview** at the foot of the chart shows the shape of the branch, not a
geographical map. The rectangle marks the part you can see. Rings mark
search results and a filled circle marks the inspected person or starting
person. Click near a person to bring their card into focus without opening
it. While the overview has focus, use the arrow keys to pan by half a screen
or **Escape** to close it. The two axes are scaled separately.

On an ancestor card, **Page Up** follows the first displayed parent on the
branch and **Page Down** retraces the displayed route towards the starting
person. A shared ancestor can have other routes. These keys move focus only.
On a large tree, the relationship list displays 64 people per page. Use
the buttons beside the range to change pages. A jump or search result can
take you directly to a person on another page. The generation limit, not
the current page or visible part of the canvas, determines the search scope.

Search the displayed generations by name or ID. Press Enter for the next
match, Ctrl+Shift+G for the previous match, or use the arrow buttons.
The match number follows your selection. Changing the generation limit also
changes which people can be found. At larger text sizes the search moves
below the branch title. On narrow windows use the menu beside **Choose…**
to show the chart controls. Zoom in for additional card detail. Choose
**Hints and reviews** to step through pending reviews, or **Recorded links**
to locate stored web or FamilySearch links. These filters leave other people
on the chart. The lack of a badge does not mean no evidence exists.
The list includes the recorded relationship types. Dashed parent links indicate
a relationship other than recorded birth, including an unspecified relationship.

Select a person with the pointer or focus their card and press Space. The
details panel follows your selection; the starting person stays in place.
The heavier line and the **Family path** text trace one shortest recorded
route from the starting person. Other links remain visible. This route
need not be the only relationship or a birth relationship.
**Explore this branch** makes the selection the new starting person. **Charts**
opens the other installed charts and chart settings. **Fit** adjusts the scale
when space changes; use the zoom controls for a fixed scale.

## Compare a downloaded tree without importing it

1. Choose **Compare tree…** and select an authorised local UTF-8 GEDCOM
   5.5.1 or 7.0 file up to 8 MiB. Nothing is sent to a website. Gramps
   skips restricted or ambiguous entries and requires an explicit past
   death date in the file. No media or external links are opened.
2. **GEDCOM matches** finds people on the displayed branch whose primary
   or alternative name matches an eligible name in the file. Case and
   spacing do not matter. A badge counts a person once, not the number
   of records. Clear the search box to see every matching person.
3. Choose **Name + year** to find namesakes who also share a birth year
   or a death year. Gramps compares birth with birth and death with death.
   It skips uncertain or competing years for that event. A shared year
   does not mean the month, day, other events or identity agree.
4. Use the arrow buttons to select a person, then **Review GEDCOM matches**
   in **Records**. Compare dates, places and sources before deciding.
   **Compare names with a shared year** shows just those candidates.
   **Review GEDCOM matches** restores the full set of eligible namesakes.
   Namesakes can be unrelated. These are local suggestions, not private
   website hints or Smart Matches. No decision merges people automatically.
5. Use the close button next to the count to clear the comparison. Leaving
   the chart or changing the starting person also releases the file index.
   If the file changes, select it again. Clearing the comparison does not
   remove citations or review decisions you have already saved.

In **Details**, edit given names and choose **Save name**. Switching cards keeps
an unsaved name draft for that person while this tree is open. **Discard** loads
the current saved name. A conflicting name edit must be reviewed before saving.
Use **Edit all person details** for surnames, alternative names, attributes,
events and other details. **Sources** opens the sources and citations already
attached to the person, family or recorded events.

## Find leads across a whole file

Select the person you want to compare. In **Records** or **Record search**,
choose the local GEDCOM option, leave **Name in the file** blank and choose
the file. Entering words runs a text search instead.

If you already chose **Compare tree…** on the chart, open a card's **Records**
tab. **Review GEDCOM matches** starts with namesakes and offers the same
groups without a second file selection. If there is no exact name match,
**Check other names by year and relative** can appear instead. It needs an
eligible year in the file, family links and a public relative on the card.
The button offers a check, not a result. Choose the separate group to see
any leads. The chart's badges and arrow buttons still count namesakes only.

**Across the file** appears when screening finds a different group to review.
It starts with the person's recorded names, including alternatives. Counts
include hidden decisions. The groups overlap; do not add their counts.

- **Name + year** compares birth with birth or death with death. The year
  must be unambiguous. A date tolerance does not widen this group.
- **Name + relative** requires a matching name in the same role: parent,
  partner or child. A person listed as a child cannot count as a parent.
- **Name + year + relative** requires both clues on one namesake. A year
  from one person and a relative from another cannot be combined.
- **Different name · year + relative** shows only people whose names do
  not match but who share both clues. This group can be available even if
  the initial list is empty. It might reveal a spelling change or another
  surname, but it can also contain unrelated people. Check the original.

Enable date and relative comparison in **Standard** or **Strong matches first**
for all four groups. A missing choice is not proof that no relationship
exists. Only eligible records and direct, reciprocal links in the file are
compared. Changing group starts at its first page, clears selections and
approvals and hides rejected results again. **All name matches** returns
to the original group. **Clear file** stops the search and releases the file.
Adding a private citation does not change a name or create a relationship.

In **Compare records**, **Same wording** ignores spaces at the ends of a
person's or relative's name. A blank name counts as missing. The comparison
keeps differences in spelling, capitalisation, internal spacing, repeated
names and event text. **Show only differences and missing values** hides
equal rows without changing either record or deciding whether they match.

## Review a page of records

Choose **Records** and select **Open Archives · name search**. **Load archives**
and **Load source types** each request one public list without sending the name
you entered. Type part of a name or code in **Filter this list locally**, then
choose an option. Narrowing the list does not remove an existing selection.
Check the full name above each list. If a filter has no selection, choose a
value before sending the search; Gramps will not assume you want all records.
Choose **Any archive** or **Any source type** to remove that restriction. The
order menu sorts results by name, role, event, date, place or source in either
direction. Select the exclusion checkbox to omit the chosen archive instead.
Changing archives clears that checkbox.
Check the selected fields before permitting the search. A list failure does
not mean that the archive holds no records.

For a birth, marriage or death, use the corresponding **Open Archives**
search. Enter both names for a marriage. Check the selected person and the
record's participants; neither the search terms nor the event date prove a
relationship.

For **Open Archives · transcriptions**, search for words or a quoted phrase.
Choose **Load transcription archives**, then select an archive to enable
**Load collections**. Choosing a collection enables **Load inventories**.
Each button requests one list using the selected parent codes, not your
search words. A new parent removes its previous child lists. Optional start
and end years describe the inventory. Check the fields and approve the search.

Use **Read full transcription** to request one page. The page reader displays
plain text and does not fetch a scan. **Find on this page locally** searches
without sending anything. Press Enter again to find the next occurrence, or
Tab to the previous and next buttons. **Back to listings** restores the
selected result. The full page and the excerpt are different versions for
local review, but the same page link cannot be cited twice for one person.

On a page with several results, type words from a name, place, date, listing,
reference or review decision in **Filter this page locally**. **Previous result**
and **Next result** stay within the page. The position counts visible items;
the number on each result still identifies its original row. Clear the field
to see the page again. Filtering clears pending citation selections and approvals,
not saved citations. A new page may require another provider request.

**Leads** separates local research planning from FamilySearch discovery.
Sign in and enable the FamilySearch integration to search. Enter the search
terms you choose to send, or enter a known provider ID. Select a candidate for
native evidence review. For a linked profile, choose possible parents, partners
or children to review the provider's relationships against the local tree.
Reviewing a candidate or dismissing a lead does not add a person or family.
The native review shows the changes before you apply them.

The optional local review queue belongs to the open tree and signed-in account.
Its filters let you revisit deferred, rejected and dismissed items. The chart
marks visible relatives with pending leads in the most recent 100 journal items
for the displayed people; the person's Leads tab can page through older reviews.
Opening the chart does not search an external service. A blank badge does not
mean a provider has searched and found nothing.
