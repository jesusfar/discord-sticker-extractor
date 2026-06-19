# Extractor de Stickers

App local en Python para descargar stickers, emojis y otros assets desde una lista de URLs.

## Ejecutar

```powershell
python app.py
```

Tambien podes abrir `ejecutar.bat` con doble clic.

No necesita instalar paquetes: usa `tkinter`, que viene incluido con Python en Windows en instalaciones normales.

## Modo asistido con Discord Web

Este es el flujo mas intuitivo:

1. Abri la app.
2. Presiona `Abrir Discord Web`.
3. En Discord Web, abri el panel de emojis o stickers.
4. En la app, presiona `Copiar script Discord Web`.
5. En el navegador, abri DevTools con `F12` o `Ctrl + Shift + I`.
6. Entra a la pestana `Console`.
7. Si Chrome o Discord bloquea pegar codigo, escribi `allow pasting` y presiona Enter.
8. Pega el script y presiona Enter.
9. La app detecta las URLs copiadas al portapapeles si `Autopegar` esta activo.
10. Presiona `Descargar`.

Si activas `Autodescargar`, la app empieza a descargar apenas detecta URLs validas en el portapapeles.

Por defecto, si un archivo con el mismo nombre ya existe en la carpeta de salida, la app lo omite. Asi evita crear copias como `archivo-2.png` o `archivo-3.png`. Activa `Sobrescribir existentes` solo si queres reemplazar lo que ya esta descargado.

## Uso manual

1. Pega las URLs en el cuadro de texto o carga un `urls.txt`.
2. Elegi una carpeta de salida.
3. Marca `Sobrescribir existentes` solo si queres reemplazar archivos ya descargados.
4. Presiona `Descargar`.

La app ordena los archivos en:

- `emojis`
- `stickers`
- `animados`
- `otros`

Tambien elimina URLs duplicadas, limpia parametros de tracking y registra errores en pantalla.
El panel lateral tiene scroll si la ventana queda baja, y la columna `Imagenes descargadas` muestra miniaturas de los archivos descargados u omitidos por existir.

## Seguridad

El script de Discord Web solo lee imagenes ya cargadas en la pagina y copia sus URLs. No pide token, no inicia sesion y no consulta APIs internas de Discord.
