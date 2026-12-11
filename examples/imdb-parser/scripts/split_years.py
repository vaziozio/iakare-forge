"""Split the IMDb parquet into one UTF-8 CSV per release year, the layout the parser service reads.

Data preparation, not platform code. Needs pyarrow, which is not a dependency of the platform: install it in a
throwaway virtual environment. The year is the year of `release_date`. Usage:
  python -I split_years.py <final_dataset.parquet> <out_dir> <first_year> <last_year>
"""

import sys
from pathlib import Path

import pyarrow.compute as pc  # type: ignore[import-not-found]
import pyarrow.csv as pacsv  # type: ignore[import-not-found]
import pyarrow.parquet as pq  # type: ignore[import-not-found]


def main() -> None:
    src, out, first, last = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
    table = pq.read_table(src)
    years = pc.year(table.column("release_date"))
    out.mkdir(parents=True, exist_ok=True)
    for year in range(first, last + 1):
        part = table.filter(pc.equal(years, year))
        path = out / f"imdb-movies-{year}.csv"
        pacsv.write_csv(part, path)
        print(f"{path.name} rows={part.num_rows} bytes={path.stat().st_size}")


if __name__ == "__main__":
    main()
