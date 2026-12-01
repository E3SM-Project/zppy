#!/bin/bash
{% include 'inclusions/batch_header.bash' %}
{% include 'inclusions/boilerplate.bash' %}
set -e
{{ environment_commands }}
set +e

set_pkg_manager
echo "${pkg_manager} list e3sm_to_cmip:"
${pkg_manager} list e3sm_to_cmip || true # If we can't print this, just continue on.

# Create temporary workdir
hash=`mktemp --dry-run -d XXXX`
workdir=tmp.{{ prefix }}.${id}.${hash}
mkdir ${workdir}
cd ${workdir}

# From the ts task
dest={{ output }}/post/{{ component }}/{{ ts_grid }}/ts/{{ frequency }}/{{ '%dyr' % (ypf) }}

tmp_dir=tmp_{{ prefix }}

# Generate CMIP ts
cat > default_metadata.json << EOF
{% include cmip_metadata %}
EOF
{
  export cmortables_dir={{ cmor_tables_prefix }}/cmip6-cmor-tables/Tables
  input_dir=${dest}/{{ '%04d' % (yr_start) }}_{{ '%04d' % (yr_end) }}
  mkdir -p $input_dir

  cp -s $dest/*_{{ '%04d' % (yr_start) }}??_{{ '%04d' % (yr_end) }}??.nc $input_dir
  dest_cmip={{ output }}/post/{{ component }}/{{ ts_grid }}/cmip_ts/{{ frequency }}
  mkdir -p ${dest_cmip}

  # If the [ts] task vert-remapped some vars (sibling directory ts_vrt_remap/),
  # replace the corresponding ts/ symlinks with ts_vrt_remap/ ones. The inline
  # regrid loop below will detect these (via readlink) and skip them.
  dest_plev={{ output }}/post/{{ component }}/{{ ts_grid }}/ts_vrt_remap/{{ frequency }}/{{ '%dyr' % (ypf) }}
  if [ -d "${dest_plev}" ]; then
    cp -sf ${dest_plev}/*_{{ '%04d' % (yr_start) }}??_{{ '%04d' % (yr_end) }}??.nc $input_dir 2>/dev/null || true
  fi

  # Gate on prc_typ (atm processing type) rather than fragile input_files
  # prefix parsing — fixes #820 where input_component="eamxx" with non-eamxx
  # input_files (e.g., "AVERAGE.nmonths_x1") caused this block to be skipped.
  {% if prc_typ in ('cam', 'eam', 'eamxx') -%}
  #add code to do vertical interpolation variables at model levels before e3sm_to_cmip
  {%- if prc_typ == 'eamxx' %}
  # ncremap reads the source vertical grid from the input file only when the
  # vertical variables carry it with CF formula_terms. Older EAMxx output does
  # not, so unless vrt_in_file is set, an explicit --vrt_in file is derived
  # below from the first file remapped (any vertical grid works).
  {%- if vrt_in_file == '' %}
  vrt_in_file=vrt_in.nc
  {%- else %}
  vrt_in_file='{{ vrt_in_file }}'
  {%- endif %}
  {%- endif %}
  IFS=',' read -ra mlvars <<< "{{ interp_vars }}"
  for var in "${mlvars[@]}"
  do
    for file in ${input_dir}/${var}_{{ '%04d' % (yr_start) }}??_{{ '%04d' % (yr_end) }}??.nc
    do
      if [ -f ${file} ]; then
        # Skip if file is no longer a symlink — a prior run of this script already
        # vert-remapped it in place (mv ${file}.plev ${file} replaced the symlink).
        # Re-running ncremap on the resulting plev file would fail (no lev/ilev dim).
        if [ ! -L "${file}" ]; then
          continue
        fi
        # Skip if [ts] already vert-remapped this var (symlink points into ts_vrt_remap/)
        if [[ "$(readlink ${file})" == *ts_vrt_remap* ]]; then
          continue
        fi
        {%- if prc_typ == 'eamxx' and vrt_in_file == '' %}
        # Derive the source vertical grid once, from a file we are about to remap.
        # This needs the [ts] task to have kept hyai,hybi and/or hyam,hybm via
        # extra_vars; newer EAMxx output may carry only one of the two pairs.
        # Use the file's P0 if present, else the reference pressure.
        if [ ! -f "${vrt_in_file}" ]; then
          vrt_vars=''
          run_nco ncks -m -v hyai,hybi ${file} > /dev/null 2>&1 && vrt_vars=hyai,hybi
          run_nco ncks -m -v hyam,hybm ${file} > /dev/null 2>&1 && vrt_vars=${vrt_vars:+${vrt_vars},}hyam,hybm
          if [[ -n "${vrt_vars}" && "${vrt_vars}" != 'hyai,hybi,hyam,hybm' ]]; then
            echo 'WARNING: '${file}' has only '${vrt_vars}' for the source vertical grid.'
            echo 'Vertical remapping then needs NCO >= 5.4.2; otherwise set vrt_in_file.'
          fi
          [[ -n "${vrt_vars}" ]] && \
            { run_nco ncks -O -v ${vrt_vars},P0 ${file} ${vrt_in_file} 2> /dev/null || \
              { run_nco ncks -O -v ${vrt_vars} ${file} ${vrt_in_file} && \
                run_nco ncap2 -A -s 'P0=100000.0' ${vrt_in_file} ; } ; }
          if [ $? != 0 ]; then
            cd {{ scriptDir }}
            echo 'Failed to derive source vertical grid file from '${file}
            echo 'Add hyai,hybi and/or hyam,hybm to the [ts] extra_vars, or set vrt_in_file explicitly.'
            echo 'ERROR (5)' > {{ prefix }}.status
            exit 5
          fi
        fi
        {%- endif %}
        #run_nco ncks --rgr xtr_mth=mss_val --vrt_fl='{{cmip_plevdata}}' ${file} ${file}.plev
        run_nco ncremap {% if scheduler == 'flux' %}--no_stdin {% endif %}{% if machine == 'dane' %}--mpi_pfx='srun -n {{ nodes }}'{% elif scheduler == 'flux' %}--mpi_pfx='flux run -n {{ nodes }}'{% else %}-p mpi{% endif %} --vrt_ntp=log --vrt_xtr=mss_val{% if prc_typ == 'eamxx' %} --ps_nm=${file}/ps --vrt_in="${vrt_in_file}"{% endif %} --vrt_out='{{cmip_plevdata}}' ${file} ${file}.plev
        if [ $? != 0 ]; then
          cd {{ scriptDir }}
          echo 'ERROR (1)' > {{ prefix }}.status
          exit 1
        fi
        #overwrite the model level data
        mv ${file}.plev ${file}
      fi
    done
  done
  {% endif -%}

  #call e3sm_to_cmip
  {% if scheduler == 'flux' %}flux run -N 1{% else %}srun -N 1{% endif %} e3sm_to_cmip \
  --output-path \
  ${dest_cmip}/${tmp_dir} \
  --var-list \
  '{{ cmip_vars }}' \
  --realm \
  {{ component }} \
  --input-path \
  ${input_dir} \
  --user-metadata \
  {{ scriptDir }}/${workdir}/default_metadata.json \
  --num-proc \
  12 \
  --tables-path \
  ${cmortables_dir}

  if [ $? != 0 ]; then
    cd {{ scriptDir }}
    echo 'ERROR (2)' > {{ prefix }}.status
    exit 2
  fi

  # Move output ts files to final destination
  mv ${dest_cmip}/${tmp_dir}/CMIP6/CMIP/*/*/*/*/*/*/*/*/*.nc ${dest_cmip}
  if [ $? != 0 ]; then
    cd {{ scriptDir }}
    echo 'ERROR (3)' > {{ prefix }}.status
    exit 3
  fi

  rm -r ${dest_cmip}/${tmp_dir}

}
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
