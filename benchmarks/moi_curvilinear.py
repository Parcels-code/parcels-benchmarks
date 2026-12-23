import numpy as np
import parcels

from .catalogs import Catalogs

runtime = np.timedelta64(2, "D")
dt = np.timedelta64(15, "m")

# The MOi files are global (4322 x 3059 points, 50 levels), which is far more than a
# GitHub-hosted runner can handle within ASV's 30-minute timeout. pset_execute_3d
# releases particles on a regular grid over most of the South Atlantic, and the
# benchmarks read only the region around it, with a margin of 5 degrees for 2 days
# of advection, and the top levels: the particles start at the surface and are
# advected in 2D.
RELEASE_LON = (-65.0, 15.0)
RELEASE_LAT = (-55.0, 0.0)
MARGIN = 5.0
REGION_LON = (RELEASE_LON[0] - MARGIN, RELEASE_LON[1] + MARGIN)
REGION_LAT = (RELEASE_LAT[0] - MARGIN, RELEASE_LAT[1] + MARGIN)
NUM_LEVELS = 5


def _delete_error_particles(particles, fieldset):
    """Delete any particle that errors out (e.g. runs aground or off the grid)"""
    any_error = particles.state >= 50
    particles[any_error].state = parcels.StatusCode.Delete


def _region_indexers(ds_mesh):
    """Index ranges of the y and x dimensions that cover REGION_LON x REGION_LAT"""
    lon, lat = ds_mesh["glamf"].values, ds_mesh["gphif"].values
    inside = (
        (lon >= REGION_LON[0])
        & (lon <= REGION_LON[1])
        & (lat >= REGION_LAT[0])
        & (lat <= REGION_LAT[1])
    )
    ys, xs = np.nonzero(inside)
    return {"y": slice(ys.min(), ys.max() + 1), "x": slice(xs.min(), xs.max() + 1)}


def _subset(ds, region):
    """Restrict a MOi dataset to the region and to the top NUM_LEVELS levels"""
    levels = {dim: slice(0, NUM_LEVELS) for dim in ds.dims if dim.startswith("depth")}
    return ds.isel({**region, **levels}, missing_dims="ignore")


def _open(entry, chunks):
    """Open a catalog entry with these dask chunks.

    Calling the entry with `chunks=...` does not override the `chunks: {}` in the
    catalog, which gives one dask chunk per file: a whole global day of all 50
    levels, so reading any part of it means reading all of it. Copying the reader
    with new arguments does override it.
    """
    return entry.reader(chunks=chunks).read()


def _load_ds(chunk):
    """Helper function to load xarray dataset from catalog with or without chunking"""
    cat = Catalogs.CAT_BENCHMARKS
    # U and V files have vertical dimension deptht, W files depthw
    chunks = (
        {"time_counter": 1, "deptht": 2, "depthw": 2, "y": chunk, "x": chunk}
        if chunk
        else {}
    )

    ds_mesh = _open(cat.moi_mesh, None)[["glamf", "gphif"]].isel(t=0)
    region = _region_indexers(ds_mesh)
    ds_mesh = _subset(ds_mesh, region)

    ds_u = _subset(
        _open(cat.moi_u, chunks)[["vozocrtx"]].rename_vars({"vozocrtx": "U"}), region
    )
    ds_v = _subset(
        _open(cat.moi_v, chunks)[["vomecrty"]].rename_vars({"vomecrty": "V"}), region
    )

    # undo the float32 -> float64 conversion when the data is decoded
    ds_u["U"] = ds_u["U"].astype("float32")
    ds_v["V"] = ds_v["V"].astype("float32")

    da_depth = _subset(_open(cat.moi_w, chunks)["depthw"], region)
    ds_mesh["depthw"] = da_depth
    ds = parcels.convert.nemo_to_sgrid(fields=dict(U=ds_u, V=ds_v), coords=ds_mesh)

    return ds


class MOICurvilinear:
    """Mercator Ocean International model data based benchmark on a curvilinear grid."""

    params = (
        [256],
        [90000],
    )
    param_names = [
        "chunk",
        "npart",
    ]

    def time_load_data_3d(self, chunk, npart):
        """Benchmark that times loading the 'U' and 'V' data arrays only for 3-D"""

        # To have a reasonable runtime, we only consider the time it takes to load two time levels
        # and two depth levels (at most)
        ds = _load_ds(chunk)
        # Parcels#3099 renamed the vertical dimension from "depth_center" to "ZC"
        zdim = "ZC" if "ZC" in ds.dims else "depth_center"
        for j in range(min(ds.sizes[zdim], 2)):
            for i in range(min(ds.sizes["time"], 2)):
                _u = ds["U"].isel({zdim: j, "time": i}).compute()
                _v = ds["V"].isel({zdim: j, "time": i}).compute()

    def pset_execute_3d(self, chunk, npart):
        ds = _load_ds(chunk)
        fieldset = parcels.FieldSet.from_sgrid_conventions(ds)
        fieldset = fieldset.to_chunk_cached_arrays()
        pclass = parcels.Particle

        # a square grid of npart particles (300 x 300)
        n = round(np.sqrt(npart))
        lon, lat = np.meshgrid(
            np.linspace(*RELEASE_LON, n), np.linspace(*RELEASE_LAT, n)
        )

        pset = parcels.ParticleSet(
            fieldset=fieldset, pclass=pclass, x=lon.ravel(), y=lat.ravel()
        )

        pset.execute(
            [parcels.kernels.AdvectionEE, _delete_error_particles],
            runtime=runtime,
            dt=dt,
            verbose_progress=False,
        )

    def time_pset_execute_3d(self, chunk, npart):
        self.pset_execute_3d(chunk, npart)

    def peakmem_pset_execute_3d(self, chunk, npart):
        self.pset_execute_3d(chunk, npart)
