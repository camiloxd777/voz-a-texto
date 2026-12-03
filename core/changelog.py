"""Notas de versión (changelog) para mostrar en la app."""

# Clave: versión (sin la "v"). Valor: lista de novedades en orden.
CHANGELOG = {
    "1.5.0": [
        "Nueva calidad «Máxima calidad» (varias pasadas + audio ralentizado).",
        "Subtítulos continuos: sin huecos vacíos entre frases.",
        "Traducción: se añade Español.",
        "Palabras por línea: opción «Personalizar».",
        "Interfaz reorganizada con menú y secciones.",
        "Notas del parche y «Cómo funciona».",
        "Limpieza automática de archivos temporales y rotación del log.",
    ],
    "1.4.0": [
        "Progreso real al transcribir (cargando modelo, extrayendo, %, traduciendo).",
        "Guardar como: elige carpeta y nombre del archivo.",
        "Arrastrar y soltar el archivo a la ventana.",
        "Se recuerdan tus preferencias.",
        "Modo claro y oscuro.",
        "Actualización automática con barra de progreso y changelog.",
        "Log de la app para diagnosticar errores.",
    ],
    "1.3.0": [
        "Idiomas de traducción bajo demanda (solo descarga lo que uses).",
        "Menor peso del paquete de actualización.",
        "Subtítulos con mejor ajuste de duración.",
    ],
}
