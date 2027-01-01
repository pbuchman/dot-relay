# Dot Relay interface

The primary task is to verify the last successful read, the next planned check
and the state of delivery. Keep the delivery channel separate from the module.
For instance, stopping mail must never look like the source stopped updating.

```
[ Dot Relay        Overview   Settings ]      [ scheduler ]
Monitoring                                      [ refresh ]
[ module, status         countdown ] [ mail to Dot        ]
[ last success   interval   actions ] [ queue, preferences ]
Latest signals
[ source     title and excerpt                mail result ]
```

Use a left-aligned overview with two unequal columns. Stack the two columns at
compact widths. In details, keep the module form alongside its run history on
large screens. Keep the signal list full width so that expanded posts remain
readable. The Netdata form has one interval and a read-only source. Keep its latest
read separate from older reports, including when a read fails or returns
zero alerts. Filter the shared signal list by source. Expand a digest to
compare instances and view the bounded mail text alongside the full list.

The first sketch used separate metric tiles. Grouping by source
instead means the timer, last good read and recovery action always stay together,
even on a phone.

- Colors use a cool fog canvas, deep spruce ink, green for actions, mint for
  monitoring, lilac for delivery, and brick for errors. Pair every status color
  with text. Keep the primary action filled and secondary actions tonal.
- Use the device's native sans serif font and tabular digits for times.
  Reserve display type for the page title and the countdown.
- The mark shows a dot traversing two arcs. Repeat that shape once in the
  scheduler dial. Use Material 3 Expressive tonal groups, shape changes on
  press, and large pill buttons. Respect reduced motion and keyboard focus.
- Render useful absolute times on the server. An optional script enhances them
  with a countdown. A due time is a plan, never proof that a check succeeded.
  Preserve open details and unsaved form inputs. Keep copying optional by
  exposing selectable text.
- A mail provider's acceptance does not confirm delivery to Dot. Show uncertain
  outcomes as such, with enough detail to investigate. Render posts as escaped
  text and keep links to their public source separate from their content.

## Mail settings

Place the sender confirmation next to the test action. It lets the owner
compare the connected Google sender with the ChatGPT account address.
Gmail acceptance, appearance in Recent emails and a matching test ID in chat
are separate observations. Keep the last two checks manual.

## Extending the panel

Use the shared shell in `app/templates/base.html`. The macros in
`app/templates/ui.html` provide the signal list, state labels, switch,
form token and SVG icons. Keep strings in English and explanatory error
messages close to the state. Place a new source in the existing overview
loop and use the same per-module schedule and history. Use the shared
`relay.css` palette and typography. No remote fonts, inline handlers or
third-party scripts are needed.

Templates render the server's state at request time. The dial counts down
to the earliest eligible check using a server timestamp and elapsed browser
time. Use **Refresh** to request a new snapshot. The demo fixes its clock,
uses fictional data and disables submit buttons. The server independently
rejects demo writes.

For visual checks follow the [offline demo procedure](testing.md). Verify
keyboard activation of summaries, visible focus, and wrapping at 320px and
desktop width. For form checks use fictional data and a local test server.
Include the browser's real POST origin in tests. A page-wide `no-referrer`
policy can make the browser submit a null origin, which the server rejects.
