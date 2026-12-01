#!/bin/bash
{% include 'inclusions/batch_header.bash' %}
{% include 'inclusions/boilerplate.bash' %}
set -e
{{ environment_commands }}
set +e

set_pkg_manager
echo "${pkg_manager} list nco:"
${pkg_manager} list nco || true # If we can't print this, just continue on.

# Create temporary workdir
hash=`mktemp --dry-run -d XXXX`
workdir=tmp.{{ prefix }}.${id}.${hash}
mkdir ${workdir}
cd ${workdir}

{% if frequency == 'monthly' %}
# --- Monthly climatologies ---
run_nco ncclimo{% if scheduler == 'flux' %} --no_stdin{% endif %} \
{% if prc_typ == 'eamxx' -%}
--case={{ case }}.{{ input_files }}.0001-01-01-00000.nc \
--fml_nm={{ fml_nm }} \
{%- else -%}
--case={{ case }} \
{%- endif %}
{%- if climo_jobs > 0 %}
--jobs={{ climo_jobs }} \
{%- elif scheduler != 'flux' %}
--jobs=${SLURM_NNODES} \
{%- endif %}
--thr=1 \
{%- if exclude %}
-n '-x' \
{%- endif %}
{%- if vars != '' %}
--vars={{ vars }} \
{%- endif %}
{%- if parallel != '' %}
--parallel={{ 'bck' if (scheduler == 'flux' and parallel == 'mpi') else parallel }} \
{%- endif %}
--yr_srt={{ yr_start }} \
--yr_end={{ yr_end }} \
--input={{ input }}/{{ input_subdir }} \
{% if mapping_file == '' -%}
--output=output \
{%- else -%}
--map={{ mapping_file }} \
--output=trash \
--regrid=output \
{%- endif %}
--prc_typ={{ prc_typ }}

{% elif frequency.startswith('diurnal') %}

# --- Diurnal cycle climatologies ---

# Create symbolic links to input files
input={{ input }}/{{ input_subdir }}
for (( year={{ yr_start }}; year<={{ yr_end }}; year++ ))
do
  YYYY=`printf "%04d" ${year}`
  for file in ${input}/{{ case }}.{{ input_files }}.${YYYY}-*.nc
  do
    ln -s ${file} .
  done
done

# Add the last file of the previous year
year={{ yr_start - 1 }}
YYYY=`printf "%04d" ${year}`
mapfile -t files < <( ls ${input}/{{ case }}.{{ input_files }}.${YYYY}-*.nc 2> /dev/null )
{% raw -%}
if [ ${#files[@]} -ne 0 ]
then
  ln -s ${files[-1]} .
fi
{%- endraw %}
# as well as first file of next year to ensure that first and last years are complete
year={{ yr_end + 1 }}
YYYY=`printf "%04d" ${year}`
mapfile -t files < <( ls ${input}/{{ case }}.{{ input_files }}.${YYYY}-*.nc 2> /dev/null )
{% raw -%}
if [ ${#files[@]} -ne 0 ]
then
  ln -s ${files[0]} .
fi
{%- endraw %}

ls {{ case }}.{{ input_files }}.????-*.nc > input.txt
if grep -q "*" input.txt; then
  cd {{ scriptDir }}
  echo 'Missing input files'
  echo 'ERROR (1)' > {{ prefix }}.status
  exit 1
fi
# Now, call ncclimo
cat input.txt | run_nco ncclimo \
--case={{ case }}.{{ input_files }} \
{%- if prc_typ == 'eamxx' %}
--fml_nm={{ fml_nm }} \
{%- endif %}
{%- if scheduler != 'flux' %}
--jobs=${SLURM_NNODES} \
{%- endif %}
--thr=1 \
{%- if exclude %}
-n '-x' \
{%- endif %}
{%- if vars != '' %}
--vars={{ vars }} \
{%- endif %}
{%- if parallel != '' %}
--parallel={{ 'bck' if (scheduler == 'flux' and parallel == 'mpi') else parallel }} \
{%- endif %}
--yr_srt={{ yr_start }} \
--yr_end={{ yr_end }} \
{%- if prc_typ == 'eamxx' and machine in ['pm-cpu', 'pm-gpu'] %}
--bfr_sz=262144 \
{%- endif %}
{% if mapping_file == '' -%}
--output=output \
{%- else -%}
--map={{ mapping_file }} \
--output=trash \
--regrid=output \
{%- endif %}
--climatology_mode=hfc

{% else %}
# --- Unsupported climatology mode ---
cd {{ scriptDir }}
echo 'Frequency '{{ frequency }}' is not a valid option'
echo 'ERROR (2)' > {{ prefix }}.status
exit 2

{%- endif %}

if [ $? != 0 ]; then
  cd {{ scriptDir }}
  echo 'ERROR (3)' > {{ prefix }}.status
  exit 3
fi

# Move regridded climo files to final destination
subdir=""
{% if frequency == 'monthly' %}
{
 subdir=clim
}
{% elif frequency.startswith('diurnal') %}
{
 subdir=clim_{{ frequency }}
}
{%- endif %}
dest={{ output }}/post/{{ component }}/{{ grid }}/${subdir}/{{ '%dyr' % (yr_end-yr_start+1) }}
mkdir -p ${dest}
mv output/*.nc ${dest}

if [ $? != 0 ]; then
  cd {{ scriptDir }}
  echo 'ERROR (4)' > {{ prefix }}.status
  exit 4
fi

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
