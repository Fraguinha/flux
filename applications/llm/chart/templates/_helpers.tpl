{{- define "llm.modelFiles" -}}
{{- $files := list -}}
{{- range .Values.models -}}
{{- $files = concat $files .files (.draftFiles | default list) -}}
{{- end -}}
{{- toJson $files -}}
{{- end -}}

{{- define "llm.routes" -}}
{{- $ports := dict -}}
{{- range .Values.instances -}}
{{- $_ := set $ports .name .port -}}
{{- end -}}
{{- $routes := dict -}}
{{- range .Values.models -}}
{{- $_ := set $routes (printf "%s:latest" .alias) (get $ports .instance) -}}
{{- end -}}
{{- toJson $routes -}}
{{- end -}}

{{- define "llm.defaultPort" -}}
{{- $instance := "" -}}
{{- range .Values.models -}}
{{- if eq .alias $.Values.defaultModel -}}
{{- $instance = .instance -}}
{{- end -}}
{{- end -}}
{{- range .Values.instances -}}
{{- if eq .name $instance -}}
{{- .port -}}
{{- end -}}
{{- end -}}
{{- end -}}
