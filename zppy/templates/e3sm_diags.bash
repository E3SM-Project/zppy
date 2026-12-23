#!/bin/bash
{% include 'inclusions/slurm_header.bash' %}

{# For SLURM, match CPU allocation to E3SM Diags multiprocessing. #}
{% set cpus_per_task = (num_workers if multiprocessing else 1) %}

{# Dane enforces step-level CPU/memory limits unless explicitly requested. #}
{% if machine == 'dane' %}
#SBATCH  --ntasks=1
#SBATCH  --cpus-per-task={{ cpus_per_task }}
#SBATCH  --mem=0
{% endif %}

{% include 'inclusions/boilerplate.bash' %}
set -e
{{ environment_commands }}
set +e

set_pkg_manager
echo "${pkg_manager} list e3sm_diags:"
${pkg_manager} list e3sm_diags || true # If we can't print this, just continue on.

# Make sure UVCDAT doesn't prompt us about anonymous logging
export UVCDAT_ANONYMOUS_LOG=False

# Basic definitions
case="{{ case }}"
short="{{ short_name }}"
www="{{ www }}"
y1={{ year1 }}
y2={{ year2 }}
Y1="{{ '%04d' % (year1) }}"
Y2="{{ '%04d' % (year2) }}"
{% if run_type == "model_vs_model" %}
ref_Y1="{{ '%04d' % (ref_year1) }}"
ref_Y2="{{ '%04d' % (ref_year2) }}"
{%- endif %}
run_type="{{ run_type }}"
tag="{{ tag }}"

results_dir=${tag}_${Y1}-${Y2}

# Create temporary workdir
hash=`mktemp --dry-run -d XXXX`
workdir=tmp.{{ prefix }}.${id}.${hash}
mkdir ${workdir}
cd ${workdir}

# Links to the input climo files are kept after the run, one directory per case and
# year range, so the paths recorded by e3sm_diags can be used to rerun a subset of
# diagnostics. Reference directories end in _ref, so test and reference data with
# the same case and years stay separate.
link_climo_file()
{
  # Jobs may share these directories, so only touch a link that is missing or
  # points to another file. Check again on failure, in case another job just made it.
  climo_file=$1
  climo_link=$2/$(basename "$1")
  if [[ ! -e "${climo_file}" ]]; then
    echo "ERROR: climo file not found: ${climo_file}"
    return 1
  fi
  [[ "${climo_link}" -ef "${climo_file}" ]] && return 0
  if [[ -e "${climo_link}" ]]; then
    echo "WARNING: ${climo_link} pointed to $(realpath "${climo_link}"), now to ${climo_file}"
  fi
  ln -sf "${climo_file}" "${climo_link}" || [[ "${climo_link}" -ef "${climo_file}" ]]
}

create_links_climo()
{
  climo_dir_source=$1
  climo_dir_destination=$2
  nc_prefix=$3
  begin_year=$4
  end_year=$5
  error_num=$6
  mkdir -p ${climo_dir_destination}
  # Remove links left from an earlier run whose files are gone.
  find ${climo_dir_destination} -maxdepth 1 -xtype l -delete
  # Glob covers both EAM monthly (${case}_VAR_*) and EAMxx monthly (${case}.{stream}_VAR_*).
  for f in ${climo_dir_source}/${nc_prefix}*_${begin_year}??_${end_year}??_climo.nc
  do
    link_climo_file "${f}" "${climo_dir_destination}"
    if [ $? != 0 ]; then
      cd {{ scriptDir }}
      echo "ERROR (${error_num})" > {{ prefix }}.status
      exit ${error_num}
    fi
  done
}

create_links_climo_diurnal()
{
  climo_diurnal_dir_source=$1
  climo_diurnal_dir_destination=$2
  nc_prefix=$3
  begin_year=$4
  end_year=$5
  error_num=$6
  mkdir -p ${climo_diurnal_dir_destination}
  # Remove links left from an earlier run whose files are gone.
  find ${climo_diurnal_dir_destination} -maxdepth 1 -xtype l -delete
  for f in ${climo_diurnal_dir_source}/${nc_prefix}.*_*_${begin_year}??_${end_year}??_climo.nc
  do
    link_climo_file "${f}" "${climo_diurnal_dir_destination}"
    if [ $? != 0 ]; then
      cd {{ scriptDir }}
      echo "ERROR (${error_num})" > {{ prefix }}.status
      exit ${error_num}
    fi
  done
}

{%- if ("lat_lon_land" in sets) %}
climo_dir_primary_land={{ output }}/post/lnd/{{ grid }}/clim_links/${case}_${Y1}-${Y2}
# Create local links to input climo files
climo_dir_source={{ output }}/post/lnd/{{ grid }}/clim/{{ '%dyr' % (year2-year1+1) }}
create_links_climo ${climo_dir_source} ${climo_dir_primary_land} ${case} ${Y1} ${Y2} 1
{% if run_type == "model_vs_model" %}
# Create local links to input climo files (ref model)
climo_dir_source={{ reference_data_path }}/{{ '%dyr' % (ref_year2-ref_year1+1) }}
climo_dir_ref_land={{ output }}/post/lnd/{{ grid }}/clim_links/{{ ref_name }}_${ref_Y1}-${ref_Y2}_ref
create_links_climo ${climo_dir_source} ${climo_dir_ref_land} {{ ref_name }} ${ref_Y1} ${ref_Y2} 2
{%- endif %}
{%- endif %}

{%- if ("lat_lon" in sets) or ("zonal_mean_xy" in sets) or ("zonal_mean_2d" in sets) or ("polar" in sets) or ("cosp_histogram" in sets) or ("meridional_mean_2d" in sets) or ("annual_cycle_zonal_mean" in sets) or ("zonal_mean_2d_stratosphere" in sets) %}
climo_dir_primary={{ output }}/post/atm/{{ grid }}/clim_links/${case}_${Y1}-${Y2}
# Create local links to input climo files
climo_dir_source={{ output }}/post/atm/{{ grid }}/clim/{{ '%dyr' % (year2-year1+1) }}
create_links_climo ${climo_dir_source} ${climo_dir_primary} ${case} ${Y1} ${Y2} 3
{% if run_type == "model_vs_model" %}
# Create local links to input climo files (ref model)
climo_dir_source={{ reference_data_path }}/{{ '%dyr' % (ref_year2-ref_year1+1) }}
climo_dir_ref={{ output }}/post/atm/{{ grid }}/clim_links/{{ ref_name }}_${ref_Y1}-${ref_Y2}_ref
create_links_climo ${climo_dir_source} ${climo_dir_ref} {{ ref_name }} ${ref_Y1} ${ref_Y2} 4
{%- endif %}
{%- endif %}


{%- if "diurnal_cycle" in sets %}
climo_diurnal_dir_primary={{ output }}/post/atm/{{ grid }}/clim_{{ climo_diurnal_frequency }}_links/${case}_${Y1}-${Y2}
# Create local links to input diurnal cycle climo files
climo_diurnal_dir_source={{ output }}/post/atm/{{ grid }}/clim_{{ climo_diurnal_frequency }}/{{ '%dyr' % (year2-year1+1) }}
create_links_climo_diurnal ${climo_diurnal_dir_source} ${climo_diurnal_dir_primary} ${case} ${Y1} ${Y2} 5
{% if run_type == "model_vs_model" %}
# Create local links to input climo files (ref model)
climo_diurnal_dir_source={{ reference_data_path_climo_diurnal }}/{{ '%dyr' % (ref_year2-ref_year1+1) }}
climo_diurnal_dir_ref={{ output }}/post/atm/{{ grid }}/clim_{{ climo_diurnal_frequency }}_links/{{ ref_name }}_${ref_Y1}-${ref_Y2}_ref
create_links_climo_diurnal ${climo_diurnal_dir_source} ${climo_diurnal_dir_ref} {{ ref_name }} ${ref_Y1} ${ref_Y2} 6
{%- endif %}
{%- endif %}

{%- if ("enso_diags" in sets) or ("qbo" in sets) or ("area_mean_time_series" in sets) or ("mp_partition" in sets) %}
# Create xml files for time series variables
ts_dir_primary={{ output }}/post/atm/{{ grid }}/ts/monthly/{{ '%dyr' % (ts_num_years) }}
{% if run_type == "model_vs_model" %}
ts_dir_ref={{ reference_data_path_ts }}/{{ ts_num_years_ref }}yr
{%- endif %}
{%- endif %}

{%- if ("tropical_subseasonal" in sets) or ("precip_pdf" in sets) %}
ts_daily_dir={{ output }}/post/atm/{{ grid }}/ts/daily/{{ '%dyr' % (ts_num_years) }}
{% if run_type == "model_vs_model" %}
ts_daily_dir_ref={{ reference_data_path_ts_daily }}/{{ ts_num_years_ref }}yr
{%- endif %}
{%- endif %}

{%- if "streamflow" in sets %}
ts_rof_dir_primary="{{ output }}/post/rof/native/ts/monthly/{{ ts_num_years }}yr"
{% if run_type == "model_vs_model" %}
ts_rof_dir_ref={{ reference_data_path_ts_rof }}/{{ ts_num_years_ref }}yr
{%- endif %}
{%- endif %}

{% if (run_type == "model_vs_model") and keep_mvm_case_name_in_fig %}
ref_name={{ ref_name }}
{%- endif %}
{% if (run_type == "model_vs_model") and not keep_mvm_case_name_in_fig %}
ref_name=""
{%- endif %}

# Run E3SM Diags
echo
echo ===== RUN E3SM DIAGS =====
echo

# Prepare configuration file
cat > e3sm.py << EOF
import os
import numpy
{%- if "area_mean_time_series" in sets %}
from e3sm_diags.parameter.area_mean_time_series_parameter import AreaMeanTimeSeriesParameter
{%- endif %}
from e3sm_diags.parameter.core_parameter import CoreParameter
{%- if "diurnal_cycle" in sets %}
from e3sm_diags.parameter.diurnal_cycle_parameter import DiurnalCycleParameter
{%- endif %}
{%- if "enso_diags" in sets %}
from e3sm_diags.parameter.enso_diags_parameter import EnsoDiagsParameter
{%- endif %}
{%- if "qbo" in sets %}
from e3sm_diags.parameter.qbo_parameter import QboParameter
{%- endif %}
{%- if "streamflow" in sets %}
from e3sm_diags.parameter.streamflow_parameter import StreamflowParameter
{%- endif %}
{%- if "mp_partition" in sets %}
from e3sm_diags.parameter.mp_partition_parameter import MPpartitionParameter
{%- endif %}
{%- if "precip_pdf" in sets %}
from e3sm_diags.parameter.precip_pdf_parameter import PrecipPDFParameter
{%- endif %}
{%- if "tc_analysis" in sets %}
from e3sm_diags.parameter.tc_analysis_parameter import TCAnalysisParameter
{%- endif %}
{%- if "lat_lon_land" in sets %}
from e3sm_diags.parameter.lat_lon_land_parameter import LatLonLandParameter
{%- endif %}
{%- if "tropical_subseasonal" in sets %}
from e3sm_diags.parameter.tropical_subseasonal_parameter import TropicalSubseasonalParameter
{%- endif %}


from e3sm_diags.run import runner

short_name = '${short}'
test_ts = '${ts_dir_primary}'
start_yr = int('${Y1}')
end_yr = int('${Y2}')
num_years = end_yr - start_yr + 1
{%- if ("enso_diags" in sets) or ("qbo" in sets) %}
ref_start_yr = {{ ref_start_yr }}
{%- endif %}

param = CoreParameter()

# Model
{%- if ("lat_lon" in sets) or ("zonal_mean_xy" in sets) or ("zonal_mean_2d" in sets) or ("polar" in sets) or ("cosp_histogram" in sets) or ("meridional_mean_2d" in sets) or ("annual_cycle_zonal_mean" in sets) or ("zonal_mean_2d_stratosphere" in sets) %}
param.test_data_path = '${climo_dir_primary}'
{%- endif %}
param.test_name = '${case}'
param.short_test_name = short_name

# Ref
{%- if ("lat_lon" in sets) or ("zonal_mean_xy" in sets) or ("zonal_mean_2d" in sets) or ("polar" in sets) or ("cosp_histogram" in sets) or ("meridional_mean_2d" in sets) or ("annual_cycle_zonal_mean" in sets) or ("zonal_mean_2d_stratosphere" in sets) %}
{% if run_type == "model_vs_obs" %}
# Obs
param.reference_data_path = '{{ reference_data_path }}'
{% elif run_type == "model_vs_model" %}
# Reference
param.reference_data_path = '${climo_dir_ref}'
param.ref_name = '${ref_name}'
param.short_ref_name = '{{ short_ref_name }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   param.test_data_path, param.reference_data_path = param.reference_data_path, param.test_data_path
   param.test_name, param.ref_name = param.ref_name, param.test_name
   param.short_test_name, param.short_ref_name = param.short_ref_name, param.short_test_name
{%- endif %}
{%- endif %}

# Output dir
param.results_dir = '${results_dir}'

# Additional settings
param.run_type = '{{ run_type }}'
param.diff_title = '{{ diff_title }}'
param.output_format = {{ output_format }}
param.output_format_subplot = {{ output_format_subplot }}
param.multiprocessing = {{ multiprocessing }}
param.num_workers = {{ num_workers }}
#param.fail_on_incomplete = True
params = [param]

# Model land
{%- if ("lat_lon_land" in sets) %}
land_param = LatLonLandParameter()
land_param.test_data_path = '${climo_dir_primary_land}'
land_param.test_name = '${case}'
land_param.short_test_name = short_name
{% if run_type == "model_vs_obs" %}
# Obs
land_param.reference_data_path = '{{ reference_data_path_land }}'
{% elif run_type == "model_vs_model" %}
# Reference
land_param.reference_data_path = '${climo_dir_ref_land}'
land_param.ref_name = '${ref_name}'
land_param.short_ref_name = '{{ short_ref_name }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   land_param.test_data_path, land_param.reference_data_path = land_param.reference_data_path, land_param.test_data_path
   land_param.test_name, land_param.ref_name = land_param.ref_name, land_param.test_name
   land_param.short_test_name, land_param.short_ref_name = land_param.short_ref_name, land_param.short_test_name
{%- endif %}
params.append(land_param)
{%- endif %}

{%- if "enso_diags" in sets %}
enso_param = EnsoDiagsParameter()
enso_param.test_data_path = test_ts
enso_param.test_name = short_name
enso_param.test_start_yr = start_yr
enso_param.test_end_yr = end_yr
{% if run_type == "model_vs_obs" %}
# Obs
enso_param.reference_data_path = '{{ obs_ts }}'
enso_param.ref_start_yr = ref_start_yr
enso_param.ref_end_yr = ref_start_yr + 10
{% elif run_type == "model_vs_model" %}
# Reference
enso_param.reference_data_path = '${ts_dir_ref}'
enso_param.ref_name = '${ref_name}'
enso_param.short_ref_name = '{{ short_ref_name }}'
enso_param.ref_start_yr = '{{ ref_start_yr }}'
enso_param.ref_end_yr = '{{ ref_final_yr }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   enso_param.test_data_path, enso_param.reference_data_path = enso_param.reference_data_path, enso_param.test_data_path
   enso_param.test_name, enso_param.ref_name = enso_param.ref_name, enso_param.test_name
   enso_param.short_test_name, enso_param.short_ref_name = enso_param.short_ref_name, enso_param.short_test_name
   enso_param.test_start_yr, enso_param.ref_start_yr = enso_param.ref_start_yr, enso_param.test_start_yr
   enso_param.test_end_yr, enso_param.ref_end_yr = enso_param.ref_end_yr, enso_param.test_end_yr
{%- endif %}
params.append(enso_param)
{%- endif %}

{%- if "tropical_subseasonal" in sets %}
trop_param = TropicalSubseasonalParameter()
trop_param.test_data_path = '${ts_daily_dir}'
trop_param.test_name = short_name
trop_param.test_start_yr = start_yr
trop_param.test_end_yr = end_yr
{% if run_type == "model_vs_obs" %}
# Obs
trop_param.reference_data_path = '{{ obs_ts }}'
trop_param.ref_start_yr = 2001
trop_param.ref_end_yr = 2010
{% elif run_type == "model_vs_model" %}
trop_param.reference_data_path = '${ts_daily_dir_ref}'
trop_param.ref_name = '${ref_name}'
trop_param.short_ref_name = '{{ short_ref_name }}'
trop_param.ref_start_yr = '{{ ref_start_yr }}'
trop_param.ref_end_yr = '{{ ref_final_yr }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   trop_param.test_data_path, trop_param.reference_data_path = trop_param.reference_data_path, trop_param.test_data_path
   trop_param.test_name, trop_param.ref_name = trop_param.ref_name, trop_param.test_name
   trop_param.short_test_name, trop_param.short_ref_name = trop_param.short_ref_name, trop_param.short_test_name
   trop_param.test_start_yr, trop_param.ref_start_yr = trop_param.ref_start_yr, trop_param.test_start_yr
   trop_param.test_end_yr, trop_param.ref_end_yr = trop_param.ref_end_yr, trop_param.test_end_yr
{%- endif %}
params.append(trop_param)
{%- endif %}


{%- if "qbo" in sets %}
qbo_param = QboParameter()
qbo_param.test_data_path = test_ts
qbo_param.test_name = short_name
qbo_param.test_start_yr = start_yr
qbo_param.test_end_yr = end_yr
qbo_param.ref_start_yr = ref_start_yr
ref_end_yr = ref_start_yr + num_years - 1
if (ref_end_yr <= {{ ref_final_yr }}):
  qbo_param.ref_end_yr = ref_end_yr
else:
  qbo_param.ref_end_yr = {{ ref_final_yr }}
{% if run_type == "model_vs_obs" %}
# Obs
qbo_param.reference_data_path = '{{ obs_ts }}'
{% elif run_type == "model_vs_model" %}
# Reference
qbo_param.reference_data_path = '${ts_dir_ref}'
qbo_param.ref_name = '${ref_name}'
qbo_param.short_ref_name = '{{ short_ref_name }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   qbo_param.test_data_path, qbo_param.reference_data_path = qbo_param.reference_data_path, qbo_param.test_data_path
   qbo_param.test_name, qbo_param.ref_name = qbo_param.ref_name, qbo_param.test_name
   qbo_param.short_test_name, qbo_param.short_ref_name = qbo_param.short_ref_name, qbo_param.short_test_name
   qbo_param.test_start_yr, qbo_param.ref_start_yr = qbo_param.ref_start_yr, qbo_param.test_start_yr
   qbo_param.test_end_yr, qbo_param.ref_end_yr = qbo_param.ref_end_yr, qbo_param.test_end_yr
{%- endif %}
params.append(qbo_param)
{%- endif %}


{%- if "area_mean_time_series" in sets %}
ts_param = AreaMeanTimeSeriesParameter()
ts_param.test_data_path = test_ts
ts_param.test_name = short_name
ts_param.start_yr = start_yr
ts_param.end_yr = end_yr
{% if run_type == "model_vs_obs" %}
# Obs
ts_param.reference_data_path = '{{ obs_ts }}'
{% elif run_type == "model_vs_model" %}
# Reference
ts_param.reference_data_path = '${ts_dir_ref}'
ts_param.ref_name = '${ref_name}'
ts_param.short_ref_name = '{{ short_ref_name }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   ts_param.test_data_path, ts_param.reference_data_path = ts_param.reference_data_path, ts_param.test_data_path
   ts_param.test_name, ts_param.ref_name = ts_param.ref_name, ts_param.test_name
   ts_param.short_test_name, ts_param.short_ref_name = ts_param.short_ref_name, ts_param.short_test_name
{%- endif %}
params.append(ts_param)
{%- endif %}

{%- if "mp_partition" in sets %}
mp_param = MPpartitionParameter()
mp_param.test_data_path = test_ts
mp_param.test_name = short_name
mp_param.short_test_name = short_name
mp_param.test_start_yr = start_yr
mp_param.test_end_yr = end_yr
{% if run_type == "model_vs_model" %}
# Reference
mp_param.reference_data_path = '${ts_dir_ref}'
mp_param.ref_name = '${ref_name}'
mp_param.short_ref_name = '{{ short_ref_name }}'
mp_param.ref_start_yr = '{{ ref_start_yr }}'
mp_param.ref_end_yr = '{{ ref_final_yr }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   mp_param.test_data_path, mp_param.reference_data_path = mp_param.reference_data_path, mp_param.test_data_path
   mp_param.test_name, mp_param.ref_name = mp_param.ref_name, mp_param.test_name
   mp_param.short_test_name, mp_param.short_ref_name = mp_param.short_ref_name, mp_param.short_test_name
   mp_param.test_start_yr, mp_param.ref_start_yr = mp_param.ref_start_yr, mp_param.test_start_yr
   mp_param.test_end_yr, mp_param.ref_end_yr = mp_param.ref_end_yr, mp_param.test_end_yr
{%- endif %}
params.append(mp_param)
{%- endif %}

{%- if "precip_pdf" in sets %}
precip_pdf_param = PrecipPDFParameter()
precip_pdf_param.test_data_path = '${ts_daily_dir}'
precip_pdf_param.test_name = short_name
precip_pdf_param.short_test_name = short_name
precip_pdf_param.test_start_yr = start_yr
precip_pdf_param.test_end_yr = end_yr
{% if run_type == "model_vs_obs" %}
# Obs
precip_pdf_param.reference_data_path = '{{ obs_ts }}'
precip_pdf_param.ref_start_yr = 2001
precip_pdf_param.ref_end_yr = 2010
{% elif run_type == "model_vs_model" %}
# Reference
precip_pdf_param.reference_data_path = '${ts_daily_dir_ref}'
precip_pdf_param.ref_name = '${ref_name}'
precip_pdf_param.short_ref_name = '{{ short_ref_name }}'
precip_pdf_param.ref_start_yr = '{{ ref_start_yr }}'
precip_pdf_param.ref_end_yr = '{{ ref_final_yr }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   precip_pdf_param.test_data_path, precip_pdf_param.reference_data_path = precip_pdf_param.reference_data_path, precip_pdf_param.test_data_path
   precip_pdf_param.test_name, precip_pdf_param.ref_name = precip_pdf_param.ref_name, precip_pdf_param.test_name
   precip_pdf_param.short_test_name, precip_pdf_param.short_ref_name = precip_pdf_param.short_ref_name, precip_pdf_param.short_test_name
   precip_pdf_param.test_start_yr, precip_pdf_param.ref_start_yr = precip_pdf_param.ref_start_yr, precip_pdf_param.test_start_yr
   precip_pdf_param.test_end_yr, precip_pdf_param.ref_end_yr = precip_pdf_param.ref_end_yr, precip_pdf_param.test_end_yr
{%- endif %}
params.append(precip_pdf_param)
{%- endif %}

{%- if "diurnal_cycle" in sets %}
dc_param = DiurnalCycleParameter()
dc_param.test_data_path = '${climo_diurnal_dir_primary}'
dc_param.test_name = '${case}'
dc_param.short_test_name = short_name
# Plotting diurnal cycle amplitude on different scales. Default is True
dc_param.normalize_test_amp = False
{% if run_type == "model_vs_obs" %}
# Obs
dc_param.reference_data_path = '{{ dc_obs_climo }}'
{% elif run_type == "model_vs_model" %}
# Reference
dc_param.reference_data_path = '${climo_diurnal_dir_ref}'
dc_param.ref_name = '${ref_name}'
dc_param.short_ref_name = '{{ short_ref_name }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   dc_param.test_data_path, dc_param.reference_data_path = dc_param.reference_data_path, dc_param.test_data_path
   dc_param.test_name, dc_param.ref_name = dc_param.ref_name, dc_param.test_name
   dc_param.short_test_name, dc_param.short_ref_name = dc_param.short_ref_name, dc_param.short_test_name
{%- endif %}
params.append(dc_param)
{%- endif %}

{%- if "streamflow" in sets %}
streamflow_param = StreamflowParameter()
streamflow_param.test_data_path = '${ts_rof_dir_primary}'
streamflow_param.test_name = short_name
streamflow_param.test_start_yr = start_yr
streamflow_param.test_end_yr = end_yr
{% if run_type == "model_vs_obs" %}
# Obs
streamflow_param.reference_data_path = '{{ streamflow_obs_ts }}'
streamflow_param.ref_start_yr = "1986" # Streamflow gauge station data range from year 1986 to 1995
streamflow_param.ref_end_yr = "1995"
{% elif run_type == "model_vs_model" %}
# Reference
streamflow_param.reference_data_path = '${ts_rof_dir_ref}'
streamflow_param.ref_name = '${ref_name}'
streamflow_param.short_ref_name = '{{ short_ref_name }}'
streamflow_param.ref_start_yr = '{{ ref_start_yr }}'
streamflow_param.ref_end_yr = '{{ ref_final_yr }}'
streamflow_param.gauges_path = '{{ gauges_path }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   streamflow_param.test_data_path, streamflow_param.reference_data_path = streamflow_param.reference_data_path, streamflow_param.test_data_path
   streamflow_param.test_name, streamflow_param.ref_name = streamflow_param.ref_name, streamflow_param.test_name
   streamflow_param.short_test_name, streamflow_param.short_ref_name = streamflow_param.short_ref_name, streamflow_param.short_test_name
   streamflow_param.test_start_yr, streamflow_param.ref_start_yr = streamflow_param.ref_start_yr, streamflow_param.test_start_yr
   streamflow_param.test_end_yr, streamflow_param.ref_end_yr = streamflow_param.ref_end_yr, streamflow_param.test_end_yr
{%- endif %}
params.append(streamflow_param)
{%- endif %}

{%- if "tc_analysis" in sets %}
tc_param = TCAnalysisParameter()
tc_param.test_data_path = "{{ output }}/post/atm/tc-analysis_${Y1}_${Y2}"
tc_param.test_name = '${case}'
tc_param.short_test_name = short_name
tc_param.test_start_yr = "${Y1}"
tc_param.test_end_yr = "${Y2}"
{% if run_type == "model_vs_obs" %}
# Obs
tc_param.reference_data_path = '{{ tc_obs }}'
# For model vs obs, the ref start and end year can be any four digit strings
# For now, use all available years from obs by default
tc_param.ref_start_yr = "1979"
tc_param.ref_end_yr = "2018"
{% elif run_type == "model_vs_model" %}
# Reference
tc_param.reference_data_path = '{{ reference_data_path_tc }}'
tc_param.ref_name = '${ref_name}'
tc_param.short_ref_name = '{{ short_ref_name }}'
tc_param.ref_start_yr = '{{ ref_start_yr }}'
tc_param.ref_end_yr = '{{ ref_final_yr }}'
# Optionally, swap test and reference model
if {{ swap_test_ref }}:
   tc_param.test_data_path, tc_param.reference_data_path = tc_param.reference_data_path, tc_param.test_data_path
   tc_param.test_name, tc_param.ref_name = tc_param.ref_name, tc_param.test_name
   tc_param.short_test_name, tc_param.short_ref_name = tc_param.short_ref_name, tc_param.short_test_name
   tc_param.test_start_yr, tc_param.ref_start_yr = tc_param.ref_start_yr, tc_param.test_start_yr
   tc_param.test_end_yr, tc_param.ref_end_yr = tc_param.ref_end_yr, tc_param.test_end_yr
{%- endif %}
params.append(tc_param)
{%- endif %}

# Run
runner.sets_to_run = {{ sets }}
runner.run_diags(params)

EOF

# Handle cases when cfg file is explicitly provided
{% if cfg != "" %}
cat > e3sm_diags.cfg << EOF
{% include cfg %}
EOF
{% if machine == 'dane' %}
command="srun --ntasks=1 --cpus-per-task={{ cpus_per_task }} --cpu-bind=cores python -u e3sm.py -d e3sm_diags.cfg"
{% else %}
command="srun -n 1 python -u e3sm.py -d e3sm_diags.cfg"
{% endif %}
{% else %}
{% if machine == 'dane' %}
command="srun --ntasks=1 --cpus-per-task={{ cpus_per_task }} --cpu-bind=cores python -u e3sm.py"
{% else %}
command="srun -n 1 python -u e3sm.py"
{% endif %}
{% endif %}


# Run diagnostics
time ${command}
if [ $? != 0 ]; then
  cd {{ scriptDir }}
  echo 'ERROR (7)' > {{ prefix }}.status
  exit 7
fi

# Copy output to web server
echo
echo ===== COPY FILES TO WEB SERVER =====
echo

# Create top-level directory
web_dir=${www}/{{ default_case }}/e3sm_diags/{{ sub }}
mkdir -p ${web_dir}
if [ $? != 0 ]; then
  cd {{ scriptDir }}
  echo 'ERROR (8)' > {{ prefix }}.status
  exit 8
fi

{% if machine in ['pm-cpu', 'pm-gpu'] %}
# For NERSC, make sure it is world readable
f=`realpath ${web_dir}`
while [[ $f != "/" ]]
do
  owner=`stat --format '%U' $f`
  if [ "${owner}" = "${USER}" ]; then
    chgrp e3sm $f
    chmod go+rx $f
  fi
  f=$(dirname $f)
done
{% endif %}

# Copy files
rsync -a --delete ${results_dir} ${web_dir}/
if [ $? != 0 ]; then
  cd {{ scriptDir }}
  echo 'ERROR (9)' > {{ prefix }}.status
  exit 9
fi

{% if machine in ['pm-cpu', 'pm-gpu'] %}
# For NERSC, change permissions of new files
pushd ${web_dir}/
chgrp -R e3sm ${results_dir}
chmod -R go+rX,go-w ${results_dir}
popd
{% endif %}

{% if machine in ['anvil', 'chrysalis'] %}
# For LCRC, change permissions of new files
pushd ${web_dir}/
chmod -R go+rX,go-w ${results_dir}
popd
{% endif %}

# Delete temporary workdir
cd ..
if [[ "${debug,,}" != "true" ]]; then
  rm -rf ${workdir}
fi

# Update status file and exit
{% raw %}
ENDTIME=$(date +%s)
ELAPSEDTIME=$(($ENDTIME - $STARTTIME))
{% endraw %}
echo ==============================================
echo "Elapsed time: $ELAPSEDTIME seconds"
echo ==============================================
rm -f {{ prefix }}.status
echo 'OK' > {{ prefix }}.status
exit 0
