# Disclaimer and legal notice

!!! warning "Read this before you use jsonl_search on personal data"
    jsonl_search is a tool. Whether you may use it on a dataset, and how, is decided by data
    protection law and by your own situation, not by the tool. You alone are responsible for
    that. This page is general information, not legal advice.

## No warranty

jsonl_search is provided under the [MIT License](https://github.com/Dantdmnl/jsonl_search/blob/main/LICENSE),
"as is", without warranty of any kind. The authors are not liable for any damage, loss of data,
fines or claims that result from using it, including incomplete or incorrect search results.
Always check results that you act on against the original data.

## Who is responsible

The authors of jsonl_search do not receive, see or store any of your data: the tool runs only on
your computer and makes no network connections. Under the General Data Protection Regulation
(GDPR, in Dutch *Algemene verordening gegevensbescherming*, AVG), the authors are therefore
neither controller nor processor of the data you search.

**You, or the organization you work for, are the controller** (*verwerkingsverantwoordelijke*,
Article 4(7) and Article 24 GDPR). Indexing, searching, exporting and storing personal data are
all *processing* (Article 4(2) GDPR), so the obligations below apply to every one of them,
including to the index file the tool creates.

Purely personal or household use, such as searching your own exported data, falls outside the
GDPR (Article 2(2)(c)). Use for work, for an association or for other people does not.

## What the GDPR asks of you

This is a summary of the obligations that matter most when you search a dataset with personal
data. Read the full text of the [GDPR](https://eur-lex.europa.eu/eli/reg/2016/679/oj) or ask your
data protection officer when in doubt.

| Obligation | What it means here |
| --- | --- |
| **Lawful basis** (Art. 6) | You need a legal ground, such as a contract, a legal obligation or a legitimate interest, for every dataset and every purpose. Having access to a file is not a legal ground |
| **Purpose limitation** (Art. 5(1)(b)) | Search only for the purpose the data was collected for, or a compatible one. Looking up people out of curiosity is not a compatible purpose |
| **Data minimisation** (Art. 5(1)(c)) | Index and export only what you need. Use `--skip-fields` to leave fields out of the index, and `export --redact` to mask fields in exports |
| **Storage limitation** (Art. 5(1)(e)) | Delete the data, the index (`purge`) and exports when the purpose is fulfilled |
| **Security** (Art. 32) | Keep data, index and exports on an encrypted drive, limit access, and do not copy them to shared or cloud folders without a reason. See [Privacy and data](privacy.md) |
| **Special categories** (Art. 9 and 10) | Health, ethnicity, religion, sexual orientation, biometrics and criminal records may only be processed under strict exceptions |
| **Records of processing** (Art. 30) | Organizations record what they process and why; add searching a dataset with this tool if it is a new processing activity |
| **Impact assessment** (Art. 35) | Large-scale processing of sensitive data, or systematic monitoring of people, may require a data protection impact assessment before you start |
| **Data breaches** (Art. 33 and 34) | If a data file, index or export is lost, stolen or seen by someone who should not see it, report it to your supervisory authority within 72 hours unless it is unlikely to pose a risk, and inform the people concerned when the risk is high |

### Rights of the people in the data

The people in your dataset keep their rights, among them access (Art. 15), correction (Art. 16)
and erasure (Art. 17). jsonl_search can help you answer an access request: search for the person,
check that the records are theirs, and export only those records. When you correct or erase data,
remember to run `reindex`, because the index still holds the old values until it is rebuilt.

### Netherlands

- A citizen service number (BSN) may only be processed where a law allows it
  (Article 46 of the *Uitvoeringswet AVG*).
- The supervisory authority is the [Autoriteit Persoonsgegevens](https://www.autoriteitpersoonsgegevens.nl/),
  also for reporting data breaches.

Other countries have their own supervisory authorities and additional rules. Outside the European
Economic Area, laws such as the California Consumer Privacy Act (CCPA) may apply instead.

## Leaked, stolen and scraped data

Do not use jsonl_search on data you did not lawfully obtain, such as data from a breach, a leak or
a "combo list", also when it is freely available online. Processing it has no lawful basis
under the GDPR, and possessing or sharing data obtained by hacking can be a crime; in the
Netherlands, for example, under Article 139g of the Criminal Code (*Wetboek van Strafrecht*).
Searching such data "to help" the people in it does not change this.

To find out whether you or your family appear in a known breach, use
[Have I Been Pwned](https://haveibeenpwned.com/) or the notification of the organization that was
breached. If you received or found leaked data, do not search it; report it to the organization
concerned or to your supervisory authority.

## Other uses that are not allowed

Do not use jsonl_search to stalk, track, profile or harass people, to collect personal data about
people without their knowledge, or for any purpose that is illegal where you or they live.

## Changes

This page can change with new versions of jsonl_search. The version in the repository is the
current one.
