"""End-to-end benchmark of advecting a particle through Copernicus Marine data.

Requires Copernicus Marine credentials, e.g. via the
COPERNICUSMARINE_SERVICE_USERNAME / COPERNICUSMARINE_SERVICE_PASSWORD
environment variables.
"""

import argparse
import inspect
import shutil
import tempfile
import time
from pathlib import Path

import copernicusmarine
import numpy as np
import parcels
import xarray as xr

# load mode -> (how the data is loaded, keyword arguments for to_chunk_cached_arrays)
MODES = {
    "as_file": ("as_file", {}),
    "ds_load": ("ds_load", {}),
    "streaming": ("streaming", {}),
    "streaming_serial": ("streaming", {"parallel": False}),
    "streaming_no_prefetch": ("streaming", {"prefetch": False}),
    "streaming_serial_no_prefetch": (
        "streaming",
        {"parallel": False, "prefetch": False},
    ),
}


def _supports_streaming_options(options):
    """Whether the installed Parcels accepts these to_chunk_cached_arrays options."""
    accepted = inspect.signature(parcels.FieldSet.to_chunk_cached_arrays).parameters
    return all(name in accepted for name in options)


def run_copernicusmarine_benchmark(mode="streaming", workdir="."):
    load_mode, streaming_options = MODES[mode]
    workdir = Path(workdir)

    ds = copernicusmarine.open_dataset(
        dataset_id="cmems_mod_glo_phy-cur_anfc_0.083deg_P1D-m",
        variables=["uo", "vo"],
        start_datetime="2024-01-01",
        end_datetime="2024-01-31",
        service="arco-geo-series",
        chunk_size_limit=1,
        minimum_depth=1,
        maximum_depth=3,
    )
    ds = parcels.convert.copernicusmarine_to_sgrid(
        fields={"U": ds["uo"], "V": ds["vo"]}
    )

    if load_mode == "as_file":
        ds.to_netcdf(workdir / "tmp.nc")
        del ds
        ds = xr.open_dataset(workdir / "tmp.nc")
    elif load_mode == "ds_load":
        ds.load()

    fieldset = parcels.FieldSet.from_sgrid_conventions(ds)

    if load_mode == "streaming":
        fieldset.to_chunk_cached_arrays(**streaming_options)

    pset = parcels.ParticleSet(fieldset, x=0, y=0, z=2)
    outfile = parcels.ParticleFile(
        workdir / "tmp.parquet",
        outputdt=np.timedelta64(1, "D"),
        mode="w",
    )

    pset.execute(
        parcels.kernels.AdvectionRK2,
        dt=np.timedelta64(1, "h"),
        runtime=np.timedelta64(30, "D"),
        output_file=outfile,
    )

    # check for correctness of the benchmark result
    np.testing.assert_allclose(pset.x, -14.034891, atol=1e-2)
    np.testing.assert_allclose(pset.y, -2.1642778, atol=1e-2)


class CopernicusMarine:
    """Advect one particle for 30 days through 31 days of Copernicus Marine surface currents.

    Times the whole run, data access included, so it depends on network bandwidth.
    The streaming variants that disable `parallel` / `prefetch` are skipped on Parcels
    versions without those options.
    """

    params = list(MODES)
    param_names = ["mode"]

    # Each run downloads data, so time a single run rather than ASV's usual repeats.
    number = 1
    repeat = 1
    rounds = 1
    warmup_time = 0
    timeout = 3600

    def setup(self, mode):
        _, streaming_options = MODES[mode]
        if not _supports_streaming_options(streaming_options):
            raise NotImplementedError(
                f"This Parcels version does not support {sorted(streaming_options)}"
            )
        self.workdir = tempfile.mkdtemp(prefix="parcels-benchmark-")

    def teardown(self, mode):
        # ASV calls teardown even when setup skipped the benchmark
        if hasattr(self, "workdir"):
            shutil.rmtree(self.workdir, ignore_errors=True)

    def time_run(self, mode):
        run_copernicusmarine_benchmark(mode=mode, workdir=self.workdir)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=list(MODES), default="streaming")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="parcels-benchmark-") as workdir:
        time_start = time.time()
        run_copernicusmarine_benchmark(mode=args.mode, workdir=workdir)
        time_end = time.time()
    print(f"Elapsed time: {(time_end - time_start):.2f}s")


if __name__ == "__main__":
    main()
