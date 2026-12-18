# Searching

A query is one or more `field:value` terms. All terms must match (AND).

```text
❯ search lastname:muller birthdate:1985
```

![The result table for lastname muller born in 1985](assets/search.svg){ loading=lazy }

## Exact and substring search

| Command | Finds |
| --- | --- |
| `search lastname:jansen` | Records whose `lastname` is `Jansen`, `JANSEN` or ` jansen ` |
| `find lastname:jans` | Records whose `lastname` contains `jans`: Jansen, Jansma, Pjansen |
| `search lastname:jansen ~email:gmail` | Exact on `lastname`, substring on `email` (`~` makes one term a substring term) |
| `count lastname:jansen` | Only the number of matches, without reading records |

Exact search ignores differences in case, accents and formatting: `muller` finds `Müller`,
`06 12 34 56 78` finds `0612345678`. [Value normalization](data.md#value-normalization) lists the
rules per kind of field. Substring search ignores case and accents too. The characters `%` and `_`
have no special meaning: `find note:50%` looks for the text `50%`.

## Values with spaces

A value runs until the next `field:` term, so quotes are rarely needed:

```text
❯ search lastname:van den berg city:utrecht
```

Use quotes when the value itself contains something that looks like a field, such as a time:

```text
❯ search note:"call back at 10:30"
```

## Field names

Field names are not case-sensitive, and each field has several accepted spellings. For a field
`FirstName` these all work: `FirstName`, `firstname`, `first_name` and the short form `first`.
`fields` lists every field with its shortest alias, and `Tab` completes them.

### Nested fields

Fields inside objects are named with dots. For this record:

```json
{"id": "C1", "address": {"city": "Utrecht", "zip": "3511 AB"}, "orders": [{"sku": "ROUTER"}]}
```

| Query | Matches |
| --- | --- |
| `search address.city:utrecht` | the city inside `address` |
| `search city:utrecht` | the same, when no other field is called `city` |
| `search orders.sku:router` | any order in the `orders` list |

When two nested fields share a last name (`home.city` and `work.city`), the short form belongs
to the first one found; use the full path for the other.

### Every field at once

`any` is a field name that stands for all fields:

```text
❯ search any:anna@example.com
❯ find any:petrov
```

Use it when you do not know where a value is stored. It is slower than naming the field on very
large files, especially with `find`.

![Searching every field for an email address](assets/any.svg){ loading=lazy }

## Dates

Fields whose name contains `date`, `birth`, `dob`, `valid` or `expir` are read as dates. A full
date in any common notation is matched exactly, and a partial date finds everything in that
period:

| Query | Finds |
| --- | --- |
| `search birthdate:1990` | every date in 1990 |
| `search birthdate:1990-07` | every date in July 1990 |
| `search birthdate:15-07-1990` | 15 July 1990, however it is written in the file |

Dates are read as day-month-year or year-month-day. A month-first date such as `07/15/1990` is
read the wrong way round. A query written the same way still finds it, because the query is read
the same way, and a search on the year alone works too; only month searches miss it.

## Phone numbers

Phone fields ignore spaces, dashes, dots and brackets, and match with or without a country code:
`search phone:+31612345678` also finds `06-12345678`, because the last nine digits are compared
too. `find phone:1234` finds numbers that contain those digits.

## Browsing results

Results appear ten per page.

| Command | Does |
| --- | --- |
| `next` or `n`, `prev` or `p` | Next or previous page |
| `page 7` | Jump to page 7 |
| `show 3` | Show result 3 of the current page in full, with every nested field |
| `show CUST-00001234` | Look up a record by an identifier value (fields such as `id`, `customer_id`, `uuid`) |
| `sample 10` | Show 10 random records from the file, without searching |

![The full record shown by show](assets/show.svg){ loading=lazy }

## Counting

`count` takes the same query as `search` and only reports how many records match. It is fast
even when millions of records match.

![Three count queries](assets/count.svg){ loading=lazy }
