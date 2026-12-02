# Wording that worked

Drawn from audits of university, association, and journal sites in November 2026, with names changed.

## Summary, large site

> The check covered the college-level pages of the website: the home page, About, Students, Degrees and Programs, Research, Alumni, and News sections, along with the college's centers and offices. That came to 307 pages and about 1,570 unique links.
>
> Fifty-six unique links are broken, spread across 75 of those pages, and most fall into three groups.
>
> - Thirty-three point to pages from the old school websites, which were retired when the school sites moved in 2025. Most sit in college news stories that link to faculty profiles, but a few are on core college pages.
> - One footer link, "Login to the CMS," returns "Not Found" and repeats across 53 pages. On 50 of those pages it is the only broken link, so updating the footer template would clear most of the pages affected.
> - Eighteen point to other university pages or outside sites that have moved or closed.

## Summary, site that blocks crawlers

> Across the first 150 public pages there are 594 unique links, and 13 seem to be broken. Five are on the association's own pages, including two email addresses that were set up as web links. The other eight are outside pages that have moved or closed, mostly in older news items and on past conference pages.

## Table rows

| Page | Broken link | Problem | Suggested fix |
|---|---|---|---|
| About the College | School of Kinesiology | Links to the retired Kinesiology site, which returns "Forbidden." | Link to https://www.example.edu/college/kinesiology/. |
| Schedule an Advising Appointment | Navigate | The advising system page returns "Not Found." | Link to the current advising page or login. |
| Contact Us | jane.doe@example.org | An email address set up as a web link, so it opens a "page not found" message. | Change it to a mailto: link. |

## Other Items to Tidy

> - Past Projects: a journal article is linked through the library proxy, which works only for users signed in to the library. The plain DOI link (https://doi.org/...) works for everyone.
> - Spring Art Galleries: the "Event Photos" link is wrapped in an Outlook Safe Links address copied from an email. It still reaches the album, but a direct link would be more stable.
> - Two pages have title problems that show in browser tabs and search results: the news list is titled "Media Center Home," and one page has no title.

## Not Confirmed

> - One journal article linked from a news story showed a security check in the browser and was not opened further.
> - The Facebook, LinkedIn, and many publisher and agency links refused automated requests. Each was opened in a web browser and works, apart from the items listed above.

## How the Links Were Checked, browser mode

> The site asks automated visitors to pass a security check, so its pages were opened one at a time in an ordinary web browser session on 22 November 2026, about four seconds apart, with nothing behind the member login. Each page's links were recorded as it loaded. Files stored on the site were requested from its file server, and links to other sites were requested directly at about one request per second per site. Links that returned an error, or that refused the automated request, were then opened individually in the browser to confirm the result.

## Email to colleagues

> Hi all,
>
> I ran a link check on the website this week (using Claude Code) and thought it might be useful. Across 373 links, 14 seem to be broken. Most are outside pages that moved, and one footer link accounts for half the pages affected, so fixing that one template would clear a lot. The full list with suggested fixes is attached.
>
> Not sure who looks after the site, but I hope it's helpful.
