# LinkedIn post — English version

Ready to publish. Attach the carousel (`docs/assets/linkedin-carousel/`)
or the demo GIF (`docs/assets/demo.gif`). Put the links in the first
comment (see `docs/linkedin/README.md`).

---

What was the rule in force in March 2025?

It sounds like a simple question. Inside a company, answering it is
usually slow work: open several versions of the same document, check
effective dates, and work out which source was actually active on that
date.

I am building Palimpsesto, an open-source project that tries to answer
that kind of question differently.

Instead of returning only the passage most similar to the question,
Palimpsesto treats each document as a timeline of versions. You can ask
what was in force on a specific date (`as-of`), see what changed between
versions, and get a warning when two sources that were both valid at the
same time contradict each other.

A synthetic example, created only for demonstration:

"How many days of annual leave does an employee get?" — as of March
2025, the source-grounded answer says 25 working days, with a citation
to document, version, section and date. At the same time, the system
flags that another document says 22 days and presents that as a possible
contradiction, rather than quietly picking one answer.

When the evidence is not enough, the system refuses to guess. For HR,
legal and quality teams, that explicit refusal can matter as much as
the answer itself.

Privacy matters here too: by default, models run locally and only
services configured by the organisation itself are used. Documents do
not need to leave the owner's infrastructure.

The project is under active development and deliberately demanding
tests. I am not presenting it as a finished product, and I am not
claiming results from real production use.

That is exactly why I am looking for a pilot company: an organisation
with versioned documents — regulations, handbooks, internal policies or
quality procedures — willing to test, in a controlled setting, whether
temporal, source-grounded answers help surface old rules, changes
between versions and contradictions between documents.

If that sounds relevant to your team, the code and documentation are in
the repository, and there is a Portuguese (European) README for readers
in Portugal.

I will put the direct links in the first comment.

Thanks for reading. Constructive comments and criticism are welcome.

#ArtificialIntelligence #HumanResources #LegalTech #RAG #Data #Portugal
