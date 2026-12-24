# Privacy: what is kept about a visitor

Use this list to write the privacy page of your site.

- The tracker sets no cookie. By default it keeps a random visitor id in the localStorage of the browser (`ghza-v`), and the visit going on in the sessionStorage (`ghza-x`, `ghza-xt`), until the tab is closed. With `data-consent="required"`, it writes neither on the device until the visitor accepts, and with `strict` it sends nothing either. The answer itself is kept (`ghza-consent`), also when it is no, unless your banner keeps it under a key of its own.
- Before consent, the server makes an id for the day from the address, the browser and a random value that it deletes the next day. A visitor cannot be followed from one day to the next this way.
- When a visitor accepts, their browser gets a random id of its own, and the visit going on continues under it. When they refuse or change their mind, the ids are erased from the device and from the page: at once when the page says it, at the next page or click when only the key of your banner changed. What was stored on the server before stays there.
- Nothing joins the visits of someone on two of your sites: each site gives its own ids.
- The tracker sends the path of a page. Of what follows the `?`, it only reads `utm_source`, `utm_medium`, `utm_campaign`, `ref` and `via`, to know the source. In the links people click, only the `utm_...` ones, `ref`, `via` and `v` (videos) are kept. An email written in the name of a source or a campaign is replaced by the word "email".
- The kind of device (phone, tablet, computer), the browser and the system are kept with each visit, without their versions.
- It also sends the site someone comes from, the text of the links they click, how long and how far they read, the speed of the page and the width of the screen, and what your pages give to `ghza()`. A link whose text is the name of the visitor sends that name.
- The address of a visitor is never stored with a visit. The address of a wrong password or code is kept until the next wrong one that comes more than 15 minutes later.
- Country, region and city come from the headers that Cloudflare or Vercel add. Without them they are not measured. Cloudflare sends the country alone until you turn on "Add visitor location headers", in its Managed Transforms.
- The dashboard asks each of your sites for its icon, once a day and over https, and keeps it in the database. Your browser loads nothing from another host.
- Visits are kept for ever, unless you choose 3, 6, 13 or 25 months in the Settings of a site. Older visits, pages, goals, clicks and speed measures are then erased for good, within the hour. The days imported from another tool that come before the first visit measured here stay. The file does not get smaller: the room is used again. Copies you made before still hold everything, and a copy also holds the random value of the day it was made: with it, someone can try addresses one by one until they find the one of a visitor of that day who had not accepted.
- A visitor who opens your site once with `?ghza_ignore=true` is not counted in that browser any more.

You decide what to tell your visitors and when to ask for their consent. The rules depend on your country.
