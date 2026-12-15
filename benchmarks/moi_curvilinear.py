import numpy as np
import parcels

from .catalogs import Catalogs

runtime = np.timedelta64(2, "D")
dt = np.timedelta64(15, "m")


def _delete_error_particles(particles, fieldset):
    """Delete any particle that errors out (e.g. runs aground or off the grid)"""
    any_error = particles.state >= 50
    particles[any_error].state = parcels.StatusCode.Delete


def _load_ds(chunk):
    """Helper function to load xarray dataset from catalog with or without chunking"""
    cat = Catalogs.CAT_BENCHMARKS
    chunks = {"time_counter": 1, "depth": 2, "y": chunk, "x": chunk} if chunk else None

    ds_u = (
        cat.moi_u(chunks=chunks).to_dask()[["vozocrtx"]].rename_vars({"vozocrtx": "U"})
    )
    ds_v = (
        cat.moi_v(chunks=chunks).to_dask()[["vomecrty"]].rename_vars({"vomecrty": "V"})
    )

    # undo the .to_dask float32 -> float64 conversion
    ds_u["U"] = ds_u["U"].astype("float32")
    ds_v["V"] = ds_v["V"].astype("float32")

    da_depth = cat.moi_w(chunks=chunks).to_dask()["depthw"]
    ds_mesh = cat.moi_mesh(chunks=None).read()[["glamf", "gphif"]].isel(t=0)
    ds_mesh["depthw"] = da_depth
    ds = parcels.convert.nemo_to_sgrid(fields=dict(U=ds_u, V=ds_v), coords=ds_mesh)

    return ds


class MOICurvilinear:
    """Mercator Ocean International model data based benchmark on a curvilinear grid."""

    params = (
        [256],
        [10000],
    )
    param_names = [
        "chunk",
        "npart",
    ]

    # pset_execute_3d ran for over 30 minutes (ASV's default timeout) on a GitHub
    # runner. Allow 2 hours, and run each benchmark once, so that a full run still
    # fits within the 6-hour limit of a GitHub-hosted job.
    timeout = 7200
    number = 1
    repeat = 1
    rounds = 1
    warmup_time = 0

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

        lon = np.linspace(-10, 10, npart)
        lat = np.linspace(-30, -20, npart)

        pset = parcels.ParticleSet(fieldset=fieldset, pclass=pclass, x=lon, y=lat)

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
