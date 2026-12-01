# Running on {{ machine }}

#flux: --job-name={{ prefix }}
#flux: --bank={{ account }}
#flux: --nodes={{ nodes }}
#flux: --output={{ scriptDir }}/{{ prefix }}.o{{ '{{id}}' }}
#flux: --exclusive
#flux: --time-limit={{ walltime | flux_duration }}
{%- if partition %}
#flux: --queue={{ partition }}
{%- endif %}
{# keeps a blank line after the header #}{{ '' }}
