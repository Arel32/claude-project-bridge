# Cómo instalar Claude Project Bridge

Unos 20 minutos, desde cero hasta que tus proyectos se hablen entre sí.

## 1. Qué necesitás

- Una computadora que quede prendida mientras usás Claude (Windows, macOS o Linux).
- Python 3.10 o más nuevo. Fijate con `python --version`.
- Un plan de claude.ai que permita conectores personalizados.
- Una cuenta gratis de [Tailscale](https://tailscale.com). También sirve otro túnel HTTPS (ver paso 6).

## 2. Instalar

```bash
git clone https://github.com/Arel32/claude-project-bridge.git
cd claude-project-bridge
pip install -r requirements.txt
cp config.example.json config.json        # en Windows: copy config.example.json config.json
```

## 3. Crear tu clave secreta

```bash
python project_bridge.py --new-secret
```

Pegá el resultado en `config.json`, en `"secret"`. La clave forma parte de la dirección del conector, y quien tenga esa dirección puede usar el puente. No la compartas, no la subas a ningún repositorio y no la guardes en carpetas sincronizadas.

## 4. Describir tus proyectos

Cada elemento de `"projects"` es un proyecto que tus proyectos de Claude van a poder consultar:

| Campo | Qué es |
|---|---|
| `name` | El nombre que usa Claude. Se busca de forma aproximada: `"precios"` encuentra `"Precios 2026"` |
| `folder` | La carpeta del proyecto. Sus archivos de texto se pueden buscar y leer |
| `card` | La ficha dentro de la carpeta. Por defecto, `_card.md` |
| `card_editable` | Con `false`, la ficha es solo de lectura (por ejemplo, el índice de una bóveda) |
| `depth` | Hasta cuántos niveles de subcarpetas busca. Por defecto, 3 |
| `extra_folders` | Otras carpetas donde buscar sin listarlas, como un respaldo de la memoria del proyecto |
| `claude_code_folder` | La carpeta de trabajo de un proyecto de Claude Code. Busca en su `CLAUDE.md`, en su memoria y en sus últimas charlas |

Otras opciones:

- `"projects_roots"`: carpetas donde **cada subcarpeta es un proyecto**, con el nombre de la subcarpeta. Así un proyecto nuevo aparece solo, sin tocar la configuración. Ejemplo: `"projects_roots": [{"folder": "D:/Sincro", "card": "_ficha.md"}]`. Las subcarpetas que empiezan con `_` o `.` no cuentan (sirve para el buzón). Además, si un proyecto que todavía no existe actualiza su ficha o hace una pregunta, se le crea su carpeta en la primera de estas carpetas y queda en la lista.
- `"discover_claude_code": true` suma solos todos los proyectos de Claude Code de esta computadora, con el nombre de su carpeta.
- `"mailbox"` es la carpeta del buzón de preguntas y respuestas. Si la ponés dentro de Google Drive o Dropbox, tus proyectos también pueden llegar al buzón con esos conectores.
- `"mailbox_hint"` es una aclaración opcional que se suma a las instrucciones de respuesta de cada mensaje, por ejemplo `"Drive: Mi PC/Compartido/buzon"`.
- `"server_name"` es el nombre que se ve en claude.ai.
- `"utc_offset_hours"` es tu huso horario (por ejemplo `-3` para Buenos Aires, `-6` para Ciudad de México o `1` para Madrid), para las fechas de los mensajes y los números de hilo.

**La autonomía sale de las fichas.** Una ficha es una página corta en markdown por proyecto: qué es, en qué estado está, qué se decidió, los números clave y dónde está cada cosa. Arrancá con pocas líneas. Cuando les des la instrucción del paso 8, cada proyecto va a mantener la suya al día con `update_card`.

## 5. Ponerlo en marcha

```bash
python project_bridge.py
```

Tenés que ver `Uvicorn running on http://127.0.0.1:8790`. Por ahora dejá esa ventana abierta (en el paso 9 hacemos que arranque solo). Abrir la dirección en el navegador no dice mucho, porque la página queda cargando mientras espera mensajes. La prueba de verdad es el paso 7.

## 6. Publicarlo con HTTPS

claude.ai necesita una dirección pública con HTTPS. Con Tailscale:

1. Instalá Tailscale e iniciá sesión.
2. Corré `tailscale funnel --bg 8790`. La primera vez te da un enlace para habilitar Funnel en tu tailnet: abrilo, aprobá y volvé a correr el comando.
3. Tu dirección queda así: `https://<nombre-del-equipo>.<tailnet>.ts.net`. Poné ese nombre de host en `"public_hosts"` de `config.json` y reiniciá el puente.

Con `--bg`, el túnel sigue activo después de reiniciar la computadora. Para apagarlo: `tailscale funnel --https=443 off`.

Con otro túnel (Cloudflare Tunnel, ngrok), apuntalo a `http://127.0.0.1:8790` y sumá su nombre de host a `"public_hosts"`.

## 7. Agregarlo a claude.ai

1. Entrá a **Configuración → Conectores → Agregar conector personalizado**.
2. Nombre: el que quieras, por ejemplo *Mis proyectos*.
3. URL: `https://<tu-host-publico>/<tu-clave>/mcp`
4. Autenticación: ninguna, porque la clave ya va en la dirección.
5. En cualquier chat, abrí el menú de herramientas y fijate que el conector esté activado.

Probalo desde un proyecto: *"Listá mis proyectos con el conector Mis proyectos."*

## 8. Que sea automático

**Lo recomendado: instalar el skill.** Comprimí la carpeta `skill/project-bridge` en un zip y subilo en claude.ai, en **Configuración → Capacidades → Skills**. Les enseña a todos los proyectos el orden a seguir, les da a todas las fichas la misma forma y cubre qué hacer si tu computadora está apagada. (El skill está en inglés; Claude lo aplica igual si le hablás en castellano.)

Si preferís no usar un skill, agregá esto en tus **preferencias personales** de claude.ai (en Configuración), así no tenés que nombrar el conector cada vez:

> Cuando te diga que otro proyecto tiene una información, o un dato vive en otro proyecto, usá el conector "Mis proyectos" para buscarlo vos sin pedirme nada: primero read_card, después search_project, y si no está, ask (queda en el buzón). Al empezar una charla, llamá a inbox con el nombre de este proyecto y contestá lo pendiente. Cuando guardes algo importante o cierres una tarea, actualizá la ficha de este proyecto con update_card.

### Respuestas automáticas (opcional)

Un proyecto de claude.ai solo funciona con un chat abierto. Por eso, sin esto, una pregunta espera en el buzón hasta que abrís el proyecto destinatario.

Si tenés [Claude Code](https://docs.claude.com/es/docs/claude-code/overview) instalado y con sesión iniciada en la misma computadora, agregá esto a `config.json` y reiniciá el servidor:

```json
"auto_answer": { "enabled": true, "model": "sonnet", "label": "Respuesta automática, armada con la ficha y los archivos de este proyecto." }
```

Solo se dispara cuando un proyecto hace una pregunta o un seguimiento: no hay nada revisando en segundo plano. Unos 10 segundos después, el servidor corre Claude Code como el proyecto destinatario, y solo ese: el conector le rechaza cualquier lectura de otro proyecto, la lista de proyectos y las herramientas que escriben. Puede leer la ficha, buscar y abrir archivos de ese proyecto: nada de consola, ni editar archivos, ni web. Si encuentra la respuesta, la escribe en el hilo marcada como automática. Si no, deja una nota y la pregunta queda abierta para cuando abras el proyecto; `pending` te las lista todas juntas.

Cada respuesta es una corrida corta de Claude Code y gasta cupo de tu plan como cualquier otra consulta. En `data/activity.log` queda anotado cuántos pasos y tokens usó cada una. Otras opciones: `delay_seconds` (espera antes de contestar, 10 por defecto), `timeout_seconds` (300), `max_parallel` (cuántas a la vez, 2), `max_per_thread` (intentos por hilo, 3) y `command` (la ruta a Claude Code si no está en el PATH).

## 9. Que arranque con la computadora

- **Windows:** `powershell -ExecutionPolicy Bypass -File scripts\install-windows-task.ps1` crea una tarea que lo arranca sin ventana al iniciar sesión y lo reinicia si se cae.
- **Linux:** usá `scripts/project-bridge.service` (las instrucciones están adentro del archivo).
- **macOS:** un LaunchAgent que corra `python3 /ruta/a/project_bridge.py` con `KeepAlive` en `true`.

## Si algo falla

| Qué pasa | Qué hacer |
|---|---|
| claude.ai no se conecta | Revisá que el puente esté corriendo, que el túnel esté activo y que el host esté en `public_hosts` |
| Error 404 | La clave de la dirección no es la misma que la de `config.json` |
| Error 421 o "Invalid Host header" | Sumá el host público a `public_hosts` y reiniciá |
| La búsqueda no encuentra nada | Usá palabras más específicas. Busca por palabras clave y reconoce raíces en castellano y en inglés |
| No ves nada con `pythonw` | Mirá `data/server.log` |

Cada uso queda anotado en `data/activity.log`, con la hora y la herramienta pero sin el contenido. Las copias de las fichas anteriores van a `data/card-history/`.
