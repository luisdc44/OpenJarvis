# Microsoft Graph en OpenJarvis

Primera fase opcional para el propietario del servidor web. En **Data Sources →
Microsoft · Solo lectura**, vincula una cuenta a la vez. Elige una cuenta personal
o profesional en Microsoft. Consulta los diez correos más recientes de la bandeja
de entrada (asunto, remitente, fecha y estado de lectura), hasta diez citas del
calendario principal en los próximos siete días o hasta veinte elementos de la
raíz de OneDrive. Las horas se presentan en la zona del navegador.

Estas vistas no descargan cuerpos, archivos ni adjuntos. No se sincronizan con la
memoria, el historial ni los modelos de chat. No hay herramientas para agentes, envíos,
ediciones ni acceso específico a buzones compartidos. El conector anterior de
Outlook por IMAP es independiente.

## Consultas desde el chat web

Escribe un comando en el chat o usa una de estas frases en conversación continua.
Abre cada cuenta para ver el detalle de la consulta.

| Comando | Ejemplo por voz |
|---|---|
| `/microsoft` | Jarvis, dame mi resumen de Microsoft. |
| `/microsoft correo` | Jarvis, revisa mis correos de Outlook. |
| `/microsoft agenda` | Jarvis, consulta mi agenda de Microsoft. |
| `/microsoft archivos` | Jarvis, lista mis archivos de OneDrive. |

El resumen reúne correo y agenda. Las consultas cubren todas las cuentas
vinculadas y respetan los límites de cada vista por cuenta. El número de correos
sin leer corresponde solo a los mensajes revisados. Una cita compartida entre
dos calendarios puede contarse dos veces. Para consultar una sola cuenta, abre
**Data Sources**. Un fallo se indica como dato no disponible.

El navegador reconoce comandos completos. Usa los comandos escritos para
evitar ambigüedad. Otras frases se procesan como chat normal y el modelo no
puede consultar estas vistas ni responder preguntas sobre el resultado anterior.
La vista se borra al cerrarla, ocultar la pestaña, cambiar de conversación o
enviar el siguiente mensaje. En conversación continua, el servicio de
transcripción recibe tu audio como de costumbre. El sintetizador recibe solo
cantidades y avisos fijos. Los asuntos, remitentes, nombres de archivo y
etiquetas de las cuentas se muestran en pantalla y quedan fuera de la síntesis.

## Configuración del servidor

Usa un solo proceso y un solo disco persistente. La interfaz web y la API deben
compartir el mismo origen HTTPS. Instala los extras server y security-signing
(incluidos en la imagen Docker). Usa una clave de propietario y mantén la clave de
integraciones separada. Quien tenga la clave de propietario podrá ver estas
consultas. Protege también el acceso al entorno del servidor y a sus copias.

1. Registra una aplicación Web con cuentas organizativas y personales. Usa la
   URI exacta del servidor seguida de
   `/v1/connectors/microsoft/oauth/callback`. Deja desmarcados los flujos
   implícitos e híbridos.
2. Configura permisos delegados User.Read, Mail.Read, Calendars.Read y Files.Read.
   Mail.Read y Files.Read permiten más lectura que las vistas de este panel.
   Al conectar se solicita también offline_access para poder renovar el acceso.
   Revisa las políticas de cada organización antes de aceptar. No se necesita
   otorgar a la aplicación acceso sin usuario a todos los buzones.
3. Configura los valores en el entorno privado del servidor. No incluyas secretos
   en el repositorio, en el chat, en capturas ni en los logs.

| Variable | Valor |
|---|---|
| OPENJARVIS_HOME | Directorio persistente existente |
| OPENJARVIS_API_KEY | Clave privada de propietario existente |
| OPENJARVIS_MICROSOFT_ORIGIN | Origen público HTTPS, sin ruta ni barra final |
| OPENJARVIS_MICROSOFT_CLIENT_ID | Identificador de aplicación de Entra |
| OPENJARVIS_MICROSOFT_PEM_FILE | Ruta al archivo privado en el servidor, por ejemplo `/etc/secrets/microsoft.pem` |
| OPENJARVIS_MICROSOFT_CACHE_KEY | Clave Fernet independiente y estable, de 32 bytes codificados en base64 URL-safe |
| OPENJARVIS_MICROSOFT_ENABLED | 1 para activar tras completar los pasos anteriores |

Genera la clave de cifrado en un entorno privado con
`python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`.
Conserva su valor en el gestor de secretos. Si se pierde, habrá que volver a
autorizar las cuentas. Esta clave de cifrado es independiente del certificado.

## Certificado de la aplicación

Antes de activar el módulo, verifica el disco persistente del servicio. Debe
cubrir `$OPENJARVIS_HOME/data/microsoft`. La plantilla gratuita de este repositorio
usa almacenamiento efímero. Consulta [la guía de Render](deployment/render.md)
antes de cambiar el disco de un servicio existente.

Para producción usa un certificado de aplicación RSA de al menos 2048 bits
firmado por una entidad certificadora de confianza. Microsoft recomienda
administrar el certificado en Azure Key Vault. Esta versión lee un archivo
privado montado en el servidor y requiere acceso local a la clave de firma.
No admite la firma remota con claves no exportables.

1. Obtén el certificado siguiendo el proceso de tu organización. Si necesitas
   solicitarlo, genera una clave y una solicitud CSR en un equipo de confianza.
   Guarda la contraseña de la clave en tu gestor y comparte con la entidad
   certificadora únicamente el archivo `microsoft.csr`. Ajusta el nombre a lo
   que te pida la entidad. Ejecuta los comandos en una carpeta privada vacía
   fuera del repositorio y de carpetas sincronizadas.

   ```sh
   umask 077
   openssl req -new -newkey rsa:3072 -keyout microsoft.key -out microsoft.csr \
     -subj "/CN=JARVIS Executive Assistant"
   ```

2. Cuando recibas el certificado público en formato PEM, guárdalo como
   `microsoft.crt`. En Entra, abre **Registros de aplicaciones → Certificados
   y secretos → Certificados** y carga únicamente ese certificado público.
   Verifica su vigencia. Usa el mismo registro de aplicación para cada cuenta.
3. Prepara el archivo privado en la carpeta protegida. Incluye una clave RSA
   sin contraseña y su certificado público. El comando solicita la contraseña
   de forma interactiva. Protege el resultado como una credencial de acceso.

   ```sh
   umask 077
   openssl pkey -in microsoft.key -out microsoft.pem && cat microsoft.crt >> microsoft.pem
   ```

4. Al preparar el despliegue autorizado, coloca `microsoft.pem` en el almacén
   de archivos secretos del servicio. En Render, el nombre `microsoft.pem`
   corresponde a `/etc/secrets/microsoft.pem`. Configura la ruta en
   `OPENJARVIS_MICROSOFT_PEM_FILE` y deja ausente
   `OPENJARVIS_MICROSOFT_CLIENT_SECRET`. Elimina las copias temporales
   sin contraseña tras verificar el montaje. Conserva el original cifrado.
5. Con esta versión instalada y el archivo disponible, ejecuta en el servidor
   `python -m openjarvis.server.microsoft_certificate`. Verifica el par y su
   vigencia localmente. La autorización real se comprueba al conectar la cuenta.
   Activa el módulo cuando la configuración esté completa. Un archivo inválido
   con el módulo habilitado impide el arranque del servidor.

Antes del vencimiento registra el certificado de reemplazo, cambia el archivo
privado, reinicia en una ventana autorizada y verifica el acceso antes de retirar
el anterior. Para pruebas aisladas sigue disponible la variable
`OPENJARVIS_MICROSOFT_CLIENT_SECRET` en lugar del archivo. Configurar ambos
métodos produce un error. El cliente usa una firma PS256 nueva al canjear
cada código y renovar cada sesión.

[Credenciales en Microsoft Entra](https://learn.microsoft.com/es-es/entra/identity-platform/how-to-add-credentials)
· [Archivos secretos de Render](https://render.com/docs/configure-environment-variables#secret-files)

## Comprobación y revocación

Prueba primero una cuenta de ensayo. Verifica el dominio de Microsoft y los
permisos pedidos. Vuelve a Data Sources y comprueba los tres apartados. Repite
con otra cuenta y verifica que los resultados cambien. Tras reiniciar el proceso,
comprueba que ambas conexiones se conservan. No registres los cuerpos HTTP, las
cookies ni los encabezados de autorización en el proxy o el servidor.

La devolución OAuth usa POST, PKCE S256 y una operación de un solo uso ligada
al navegador mediante una cookie HTTPS HttpOnly de diez minutos. Si reinicias
durante el inicio de sesión o abres otro flujo en el mismo navegador, vuelve a
empezar. Los tokens de acceso se usan en memoria. Los de renovación y los
identificadores se cifran en `$OPENJARVIS_HOME/data/microsoft/accounts.enc`.

**Desconectar** elimina la autorización almacenada localmente. Para retirar
el consentimiento en origen usa la administración de aplicaciones de la cuenta
Microsoft correspondiente. Para detener el módulo completo, desactiva
OPENJARVIS_MICROSOFT_ENABLED y reinicia. Esto conserva el archivo cifrado.
