# Large files

jsonl_search is made for files that do not fit in memory. This page explains what indexing
costs and how to tune it.

## How indexing works

1. **Parsing.** The file is split into as many parts as there are workers, cut at line ends.
   Each worker reads its part in 32 MB blocks and writes the values it finds to its own
   temporary database. The progress bar follows this step.
2. **Collecting.** The worker results are combined into one staging table.
3. **Writing the index.** The staging table is sorted once and written as the final index. On
   large files this is the longest step; it shows a spinner instead of a percentage.
4. **Swapping in.** The finished index replaces the old one in one step.

Until the last step the old index is left alone: when indexing is cancelled with `Ctrl+C` or
fails, you can keep searching with it, and the temporary files are removed.

As a rough guide, the 130 MB [demo file](demo.md) indexes in about 15 seconds with 8 workers. Time
grows roughly in line with the number of values in the file.

## Disk space

The finished index is usually 70 to 100 percent of the size of the data file, more when records
are short and have many fields. While indexing, the staging table and the sort need about as
much again. The tool warns when the folder has less free space than twice the data file.

To keep the index on another drive, for example a fast SSD:

```text
python jsonl_search.py D:\data\records.jsonl --index E:\indexes\records.idx
```

The temporary files are written next to the index, not next to the data file.

## Workers

`--workers` sets the number of processes that read the file. More workers help until the disk
cannot deliver data faster.

- On an SSD, use all cores (the default on Linux and macOS).
- On Windows the default is half the cores, because starting processes costs more there. Try
  all cores on a fast SSD.
- On a hard disk or network drive, 2 to 4 workers is often faster than more, because they read
  from different places at once.
- Each worker uses up to a few hundred megabytes of memory.

## Making the index smaller

- Keep the default `--max-value-length 1024`, or lower it, so long text and embedded images are
  not indexed.
- Leave out fields you never search with `--skip-fields`, for example
  `--skip-fields "raw.*,html,*_blob"`.

Both are applied when the index is built: run `reindex` after changing them.

## When the data file changes

The index stores the size and modification time of the data file. When either differs at start,
the tool warns that results may be wrong; run `reindex`. An index older than 30 days also
produces a reminder. The index stores byte positions, so after the data file changes, even old
records can be read from the wrong place until you reindex.
