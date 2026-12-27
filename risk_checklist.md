# Risk checklist for small web apps that store user data

Each line describes a common fault. Check for it on a test copy of the app, and skip lines that do not apply.

## Who can see or change what
- Changing an ID in the web address or request opens another user's record.
- Admin actions are hidden from ordinary users, but still work when requested directly.
- Search, lists or exports include other people's records.
- Private uploads open for anyone with the link, even when signed out.
- The server sends personal details that the screen does not show.
- Secret keys are in the page's code, or the database is readable without sign-in.

## Signing in and out
- After sign-out, the Back button still shows private pages.
- Other devices stay signed in after a password change or account closure.
- Password reset links work twice or never expire.
- Nothing stops someone from guessing passwords again and again.
- The same email with a capital letter or extra space makes a second account.

## Saving, editing and deleting
- A double-click or refresh saves the same thing twice.
- Two people edit one record, and the first save is silently lost.
- The app says "Saved" when the save failed.
- A task with several steps stops halfway and leaves incomplete data.
- Data is kept in one browser only and is missing on other devices.
- Deleting one item breaks or removes others linked to it.
- Deleted items still appear in search, counts or exports.
- Closing an account leaves the person's data or files behind.

## What people type and upload
- A required field can be filled with just spaces.
- Apostrophes, accents or emoji are rejected or come back garbled.
- Very long text, zero or negative numbers cause errors or nonsense results.
- Rules are checked only in the browser, so direct requests to the server skip them.
- HTML, script or database commands typed into a field take effect.
- Oversized, empty or wrong-type uploads are accepted or crash the page.

## What the app shows
- After an edit, another page still shows the old value.
- A new user with no data sees a blank page or an error.
- Long lists skip or repeat items, or sort only the items on screen.
- Dates shift by a day between time zones, or day and month swap.

## When something fails or changes
- Typed work is lost when the sign-in expires or the connection drops.
- If email, payments or another outside service fails, nobody is told.
- Error messages are unhelpful, or reveal technical or personal details.
- Records made before an update no longer open or save.
- Pages break on phones or in some browsers, or only work with a mouse.
- There is no backup, or nobody has tried restoring one.
