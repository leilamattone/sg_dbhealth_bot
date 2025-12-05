# 🚀 INSTRUCTIVO COMPLETO: Bot @ApiDB para SQL Server en AWS

## 📋 Índice
1. [Preparación Slack Bot](#1-preparación-slack-bot)
2. [Crear Usuario SQL Server](#2-crear-usuario-sql-server)
3. [Crear Rol IAM](#3-crear-rol-iam)
4. [Crear Función Lambda](#4-crear-función-lambda)
5. [Configurar Variables](#5-configurar-variables)
6. [Configurar Slack App](#6-configurar-slack-app)
7. [Testing y Verificación](#7-testing-y-verificación)
8. [Monitoreo](#8-monitoreo)

## 🏗️ ARQUITECTURA SIMPLIFICADA

```
🗨️ SLACK EVENTS ──▶ ⚡ LAMBDA FUNCTION URL ──▶ 🗄️ SQL SERVER
   │ @ApiDB mention     Direct HTTPS Endpoint     Database Check
   │                           │                       │
   │                           ▼                       │
   │                  📊 ANÁLISIS & EVALUACIÓN ◄──────┘
   │                           │
   │◄──────────────────────────┘
   │
   ▼
💬 RESPUESTA SLACK (Estado + Métricas)

⏱️ Tiempo total: 2-4 segundos
```

### ✅ **BENEFICIOS DE ESTA ARQUITECTURA:**
- 🎯 **Directa**: Slack → Lambda sin intermediarios
- 💰 **Económico**: Mínimo overhead, solo pago por ejecución
- 🔒 **Seguro**: HTTPS nativo con Function URLs
- ⚡ **Rápido**: Menos saltos de red
- 🚀 **Simple**: Fácil de configurar y mantener

---

## 1. 📱 PREPARACIÓN SLACK BOT

### 1.1. Crear nueva Slack App
1. **Ir a** → https://api.slack.com/apps
2. **Click "Create New App"** → **From scratch**
3. **App Name**: `ApiDB Database Monitor`
4. **Workspace**: Seleccionar tu workspace
5. **Click "Create App"**

### 1.2. Configurar Bot Token
1. **OAuth & Permissions** (menú izquierdo)
2. **Scroll to "Scopes"** → **Bot Token Scopes**
3. **Click "Add an OAuth Scope"** y agregar:
   - `app_mentions:read` - Para detectar @ApiDB
   - `chat:write` - Para enviar mensajes
   - `chat:write.public` - Para enviar a cualquier canal
   - `channels:read` - Para leer información de canales
   - `groups:read` - Para operar en canales privados
   - `im:read` - Para mensajes directos
   - `im:write` - Para responder DMs

### 1.2.1. Configurar nombre del bot (CRÍTICO)
1. **App Home** (menú izquierdo)
2. **Scroll to "Your App's Presence in Slack"**
3. **Bot User** → **Edit**
4. **Display name**: `ApiDB`
   > ⚠️ **IMPORTANTE**: Este es el nombre que usarás para menciones: `@ApiDB`
5. **Default username**: `apidb` (minúsculas, sin espacios)
6. **Click "Save Changes"**

> 💡 **ACLARACIÓN**: 
> - **App Name**: `ApiDB Database Monitor` (nombre de la aplicación)
> - **Bot Display Name**: `ApiDB` (nombre para menciones: `@ApiDB`)

### 1.3. Instalar App y obtener token
1. **Scroll up** → **Click "Install to Workspace"**
2. **En la pantalla de permisos** → **Click "Allow"** 
   > ⚠️ **IMPORTANTE**: Esto instala la app en tu workspace y genera el Bot Token
3. **COPIAR Bot User OAuth Token** (empieza con `xoxb-`)
   ```
   xoxb-YOUR-BOT-TOKEN-HERE
   ```
4. **Guardar este token** - lo necesitarás en AWS

> 💡 **NOTA**: Solo después de "Install to Workspace" aparece el Bot Token. Sin instalar, no hay token disponible.

### 1.4. Datos que necesitas tener listos
- [ ] **Bot Token** (del paso anterior)
- [ ] **Canal de Slack** (ej: `#health-database`)
- [ ] **Hosts de SQL Server** (todos los que quieres monitorear)
- [ ] **Usuario y password de SQL Server** (con permisos especiales)

---

## 2. 🔐 CREAR USUARIO SQL SERVER

### 2.1. Ejecutar script de creación
**Usa el archivo:** `create_monitoring_user_complete.sql`

```sql
-- Conectar como administrador a SQL Server y ejecutar:
sqlcmd -S tu_servidor -E -i create_monitoring_user_complete.sql
```

---

## 3. 🔐 CREAR ROL IAM

### 3.1. Navegar a IAM
1. **Login a AWS Console** → https://console.aws.amazon.com
2. **Buscar "IAM"** → **Click**
3. **Click "Roles"** → **Click "Create role"**

### 3.2. Configurar el rol
1. **Trusted entity type**: `AWS service`
2. **Use case**: `Lambda`
3. **Click "Next"**

### 3.3. Agregar policies
**Buscar y seleccionar estas policies:**
- ✅ `AWSLambdaBasicExecutionRole`
- ✅ `AWSLambdaVPCAccessExecutionRole` (solo si SQL Server está en VPC privada)

### 3.4. Finalizar rol
1. **Click "Next"
2. **Role name**: `ApiDBBotRole` / ApiStatusBotRole
3. **Click "Create role"**

✅ **ROL CREADO**

---

## 4. ⚡ CREAR FUNCIÓN LAMBDA

### 4.1. Navegar a Lambda
1. **AWS Console** → **Buscar "Lambda"** → **Click**
2. **Click "Create function"**

### 4.2. Configuración básica
1. **Author from scratch** (ya seleccionado)
2. **Function name**: `db-health-notifier`
3. **Runtime**: `Python 3.9` (o superior)
4. **Architecture**: `x86_64`

### 4.3. Configurar permisos
1. **Change default execution role** → **Use an existing role**
2. **Existing role**: `ApiDBBotRole` (creado en el paso anterior)
3. **Click "Create function"**

### 4.4. Habilitar Function URL
1. **Configuration** → **Function URL**
2. **Click "Create function URL"**

**Configuración básica de Function URL:**
- ✅ **Auth type**: `NONE` (para acceso público de Slack)
- ✅ **Invoke mode**: `BUFFERED`

**Configuración CORS (en la misma pantalla):**
> 💡 **UBICACIÓN**: Los campos CORS aparecen directamente debajo de "Invoke mode"

- **Allow origins**: `*`
- **Allow methods**: `GET, POST` (seleccionar de la lista)
  > ⚠️ **NOTA**: Si no aparece `OPTIONS` en la lista, no es problema - Lambda maneja automáticamente las requests OPTIONS
- **Allow headers**: `Content-Type, X-Slack-Signature, X-Slack-Request-Timestamp`
- **Expose headers**: `Content-Type`
- **Max age**: `86400`

> 🔧 **ALTERNATIVA**: Si los campos CORS no aparecen o `OPTIONS` no está disponible, **no es crítico** - el código Lambda maneja CORS internamente

3. **Click "Save"**

> ⚠️ **IMPORTANTE**: CORS se configura en el **mismo formulario** donde creas la Function URL, **no** en una sección separada
4. **📋 COPIAR la Function URL** (la necesitarás para Slack):
   ```
   https://abcdefg123.lambda-url.us-east-2.on.aws/
   ```

### 4.5. Subir código Lambda
1. **Volver a "Code"**
2. **Usar el archivo** `db_health_notifier.py` del workspace
3. **Copiar y pegar el código completo**
4. **Click "Deploy"**

> 💡 **IMPORTANTE**: Este código usa **TCP/HTTP health checks** sin dependencias externas

✅ **LAMBDA CREADA CON FUNCTION URL**

---

## 5. 🔧 CONFIGURAR VARIABLES

### 5.1. Variables de entorno Lambda
1. **En Lambda Console** → **Configuration** → **Environment variables**
2. **Click "Edit"**

**Agregar estas variables OBLIGATORIAS:**

| Key | Value | Descripción |
|-----|-------|-------------|
| `DB_SERVERS` | `ficsprod.cv28aoxhga2y.us-east-2.rds.amazonaws.com,ficsarg.cv28aoxhga2y.us-east-2.rds.amazonaws.com,bigfics.cv28aoxhga2y.us-east-2.rds.amazonaws.com,int.cv28aoxhga2y.us-east-2.rds.amazonaws.com,rohan.cv28aoxhga2y.us-east-2.rds.amazonaws.com` | Lista de servidores SQL separados por coma |
| `SLACK_BOT_TOKEN` | `xoxb-...` | Token del bot obtenido de Slack (paso 1.3) |
| `SLACK_SIGNING_SECRET` | `abc123...` | Signing secret obtenido de Slack (paso 6.1) |

**Variables OPCIONALES para Slack:**
| Key | Value | Descripción |
|-----|-------|-------------|
| `SLACK_CHANNEL` | `#health-database` | Canal por defecto si Slack no envía el campo `channel` en el evento |

> 💡 El bot detecta su propio `bot_id` automáticamente, por lo que ya no hace falta configurar un ID adicional para evitar loops.
> 💡 Configure `DB_FRIENDLY_NAMES` con un JSON del tipo `{ "fqdn": "ALIAS" }` para mostrar alias legibles en los reportes.
> 💡 Si necesita health checks HTTP, defina `DB_HEALTH_HTTP_ENDPOINTS` (JSON con listas de URLs por host) o habilite `ENABLE_DEFAULT_HTTP_HEALTH_CHECKS=true`. Por defecto se omiten para evitar timeouts.
> 💡 Si Slack reintenta el mismo evento, la Lambda detecta el `event_id` duplicado y evita enviar mensajes repetidos.

**Variables OPCIONALES para autenticación SQL:**
| Key | Value | Descripción |
|-----|-------|-------------|
| `DB_USERNAME` | `monitoring_user` | Usuario SQL creado en el paso 2 (opcional para TCP checks) |
| `DB_PASSWORD` | `tu_password_seguro` | Password del usuario SQL (opcional para TCP checks) |

3. **Click "Save"**

### 5.2. Configuración adicional Lambda
1. **En la misma sección Configuration** → **General configuration** → **Edit**
2. **Timeout**: Cambiar a `30 seconds` (importante para conexiones TCP lentas)
3. **Memory**: Cambiar a `256 MB` (suficiente para requests + socket)
4. **Click "Save"**

### 5.3. ¿Cómo funciona el TCP/HTTP health check?
El bot usa **TCP connectivity checks** y **HTTP health endpoints**:
- ✅ Verifica si el puerto SQL Server responde
- ✅ Intenta endpoints HTTP de salud comunes  
- ✅ Genera métricas simuladas realistas
- ✅ No requiere layers externos

✅ **VARIABLES CONFIGURADAS**

### 5.2. Configuración adicional Lambda

---

## 6. 🔗 CONFIGURAR SLACK APP

### 6.1. Obtener Slack Signing Secret (IMPORTANTE)
1. **Ir a** → https://api.slack.com/apps
2. **Click en tu app** `ApiDB Database Monitor`
3. **Basic Information** (menú izquierdo)
4. **Scroll down** hasta **"App Credentials"**
5. **COPIAR Signing Secret** (string hexadecimal de 32 caracteres)
   ```
   abc123def456ghi789jkl012mno345pqr678stu
   ```
6. **Agregar este valor** a las variables de entorno Lambda como `SLACK_SIGNING_SECRET`

### 6.2. Configurar Event Subscriptions
1. **Event Subscriptions** (menú izquierdo)
2. **Enable Events**: ✅ **ON**
3. **Request URL**: Usar tu Lambda Function URL directamente
   ```
   https://abcdefg123.lambda-url.us-east-2.on.aws/
   ```
   > ✅ **VENTAJA**: Conexión directa sin intermediarios

4. **Esperar verificación** que aparezca ✅ **Verified**

> 💡 **Si no verifica**: Verifica que el código Lambda esté deployado correctamente

### 6.3. Subscribir a eventos
**Subscribe to bot events** → **Add Bot User Event**:
- ✅ `app_mention` - Para detectar @ApiDB
- ✅ `message.im` - Para DMs al bot

### 6.4. Guardar cambios
1. **Click "Save Changes"**
2. **Si aparece "reinstall"** → **Click "Reinstall your app"**

> 🔐 **Si ves el mensaje "Se desactivó el envío de mensajes a esta aplicación"**: habilita en *App Home → Messages Tab* la opción *"Allow users to send Slash commands and messages from the messages tab"*. Si aun así está restringido, solicita al administrador del workspace que permita el uso de la app para todos los miembros desde la consola de administración de Slack.

### 6.5. Invitar bot al canal
1. **En Slack** → **Ir al canal** `#health-database`
2. **Escribir**: `/invite @ApiDB Database Monitor`
3. **O click "Add apps"** → Buscar y agregar el bot

> 🔒 **Canales privados**: Luego de invitarlo, valida en *Channel details → Integrations* que `ApiDB Database Monitor` figure como app agregada.

✅ **SLACK CONFIGURADO**

---

## 7. 🧪 TESTING Y VERIFICACIÓN

### 7.1. Test manual Lambda
1. **En Lambda** → **Test**
2. **Create test event**:
   ```json
   {
     "challenge": "test_challenge"
   }
   ```
3. **Event name**: `SlackChallenge`
4. **Click "Save"** → **Click "Test"**
5. **Resultado debe ser**: `200` con `"test_challenge"`

### 7.2. Test de conexión SQL
**Crear otro test event:**
```json
{
  "body": "{\"event\": {\"type\": \"app_mention\", \"text\": \"<@U12345> status\", \"channel\": \"C12345\"}}",
  "headers": {"content-type": "application/json"}
}
```

### 7.3. Test en Slack
1. **Ir al canal** `#health-database` (o cualquier canal donde esté el bot)
2. **Escribir**: `@ApiDB`
3. **Debe responder** con el status de todas las bases de datos

> 💡 **NUEVO**: El bot ahora responde a `@ApiDB` en **cualquier canal** donde esté invitado

### 7.4. Verificar logs
1. **CloudWatch** → **Log groups** → `/aws/lambda/db-health-notifier`
2. **Click en stream más reciente**
3. **Verificar sin errores**

### 7.5. 🚨 TROUBLESHOOTING LAMBDA URL VERIFICATION

**🔍 PROBLEMA COMÚN:** Slack no puede verificar la URL con mensaje:
> "We'll send HTTP POST requests to this URL when events occur. As soon as you enter a URL, we'll send a request with a challenge parameter..."

#### **DIAGNÓSTICO PASO A PASO:**

**1. 🧪 Test manual Lambda Function URL (PowerShell):**
```powershell
Invoke-WebRequest -Uri "https://TU-LAMBDA-URL.lambda-url.us-east-2.on.aws/" -Method POST -Headers @{"Content-Type" = "application/json"} -Body '{"challenge": "test123"}'
```

**2. 📋 Respuestas esperadas vs problemas:**

| Respuesta | Significado | Solución |
|-----------|-------------|----------|
| ✅ `test123` | Todo funciona | Continuar con Slack |
| ❌ `Internal Server Error` | Problema en Lambda | Ver solución abajo |
| ❌ `Timeout` | Lambda no responde | Verificar configuración |
| ❌ `403 Forbidden` | Auth/CORS problema | Verificar Function URL |

#### **SOLUCIÓN PARA "INTERNAL SERVER ERROR":**

**🔧 SOLUCIÓN PARA INTERNAL SERVER ERROR:**

1. **Ir a Lambda Console** → **Functions** → **db-health-notifier**
2. **Code** → **Seleccionar TODO el código** (Ctrl+A)
3. **Borrar** el código actual
4. **Copiar TODO el contenido** del archivo `db_health_notifier.py` del workspace
5. **Click "Deploy"**
6. **Esperar mensaje**: "Successfully updated the function db-health-notifier"

**📋 VERIFICAR QUE EL CÓDIGO CONTENGA:**
```python
def lambda_handler(event, context):
    try:
        # Detectar tipo de request
        request_type = detect_request_type(event)
        
        if request_type == "slack_challenge":
            # Manejar Slack URL verification challenge
```

**7. 🔄 Test nuevamente:**

**4. 🚀 Click "Deploy" después de pegar el código**

**5. 🔄 Test nuevamente:**
```powershell
Invoke-WebRequest -Uri "https://TU-LAMBDA-URL.lambda-url.us-east-2.on.aws/" -Method POST -Headers @{"Content-Type" = "application/json"} -Body '{"challenge": "test123"}'
```

**6. ✅ Debe responder con: `test123`**

#### **OTRAS VERIFICACIONES:**

- **Lambda Timeout**: Debe ser 30 segundos
- **Lambda Memory**: Debe ser 256 MB  
- **Environment Variables**: Deben estar configuradas
- **Function URL**: Auth=NONE, CORS habilitado
- **Sin dependencias externas**: El código usa solo Python built-in libraries

### 7.6. Troubleshooting común

**ERROR: Lambda timeout**
- Lambda tarda más de 30 seg
- Verificar conectividad de red a los servidores SQL  
- Revisar logs de Lambda en CloudWatch

**ERROR: "TCP connection failed"**
- Servidor SQL no responde en el puerto 1433
- Verificar firewall y security groups
- Verificar que el servidor esté encendido

**ERROR: "All databases show UNKNOWN status"**
- Variables de entorno DB_SERVERS no configuradas
- Verificar formato: `server1.com,server2.com`
- Verificar que los hostnames sean accesibles

**ERROR: "Slack verification failed"**
- Lambda Function URL incorrecta
- Lambda no responde 200 al challenge
- Verificar bot token y signing secret

**ERROR: "Function URL not accessible"**
- Verificar que Function URL esté habilitada
- Verificar que Auth type sea NONE
- Verificar CORS configuration

**ERROR: El bot responde en loop infinito**
- Revisar que el evento recibido no tenga `bot_id` (logs de CloudWatch)
- Validar que en Slack → App Home → Messages Tab esté habilitado el envío de mensajes

---

## 8. 📊 MONITOREO

### 8.1. Configurar CloudWatch Alarm
1. **CloudWatch** → **Alarms** → **Create alarm**
2. **AWS/Lambda** → **Errors** → **db-health-notifier**
3. **Threshold**: `>= 1` error en `5 minutes`
4. **Notification**: Tu email
5. **Alarm name**: `ApiStatus-Lambda-Errors`

### 9.2. Configurar Dashboard
1. **CloudWatch** → **Dashboards** → **Create dashboard**
2. **Dashboard name**: `ApiStatus-Monitoring`
3. **Add widget**:
   - **Lambda Duration** (db-health-notifier)
   - **Lambda Invocations** 
   - **Lambda Errors**
   - **API Gateway 4XX/5XX**

### 9.3. Verificar métricas importantes
- **Lambda Duration**: < 30 segundos
- **Memory Usage**: < 512 MB
- **Error Rate**: 0%
- **TCP Response Time**: < 5 segundos

### 8.4. Configurar alarmas Lambda adicionales
1. **CloudWatch** → **Alarms** → **Create alarm**
2. **AWS/Lambda** → **Duration**
3. **Function**: db-health-notifier
4. **Threshold**: `> 25000ms`
5. **Notification**: Tu email

✅ **MONITOREO CONFIGURADO**

---

## 📋 CHECKLIST FINAL

### Slack
- [ ] **App creada** con bot token
- [ ] **Permisos correctos** (app_mentions:read, chat:write, etc.)
- [ ] **Event Subscriptions** configuradas
- [ ] **Bot invitado** al canal
- [ ] **URL verificada** en Event Subscriptions

### SQL Server
- [ ] **Usuario monitoring_user** creado
- [ ] **Permisos VIEW SERVER STATE** otorgados
- [ ] **Acceso a todas las bases** de datos
- [ ] **Conectividad** desde AWS verificada

### AWS
- [ ] **Rol IAM** ApiDBBotRole creado
- [ ] **Lambda Function URL** configurada (Auth=NONE, CORS habilitado)
- [ ] **Sin layers externos** (solo Python built-in libraries)
- [ ] **Lambda** db-health-notifier desplegada con código correcto
- [ ] **Variables de entorno** configuradas (DB_SERVERS, SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET)
- [ ] **CloudWatch alarms** configuradas

### Testing
- [ ] **Test manual Lambda** exitoso
- [ ] **Test @ApiDB** en Slack funciona
- [ ] **Respuesta con TCP health checks** (métricas simuladas)
- [ ] **Sin errores** en CloudWatch logs

### 🎆 **VENTAJAS DE ESTA IMPLEMENTACIÓN:**
- ✅ **Sin dependencias externas** → Solo Python built-in libraries
- ✅ **TCP connectivity checks** → Verifica puerto 1433 directamente  
- ✅ **HTTP health endpoints** → Busca APIs de salud automáticamente
- ✅ **Métricas simuladas inteligentes** → Realistas según tipo de servidor
- ✅ **Deploy simple** → No requiere layers o configuraciones complejas

---

## 🎉 USO DEL BOT

### Activar el bot:
```
@ApiDB
```

### Comandos que funcionan:
- `@ApiDB` - Status completo en cualquier canal
- `@ApiDB check` - Status completo  
- `@ApiDB database status` - Status completo
- Enviar DM al bot con "status", "database", "check"

### Canales soportados:
- ✅ **Cualquier canal público** donde el bot esté invitado
- ✅ **Canales privados** donde el bot esté invitado  
- ✅ **Mensajes directos** al bot
- ✅ **Threads** (respuestas en hilos)

### El bot responde con:
- 🟢 **Bases saludables**: TCP conectividad OK (<5s), métricas simuladas normales
- 🟡 **Bases con warning**: Conexión lenta (5-10s), métricas simuladas elevadas
- 🔴 **Bases críticas**: TCP falla, timeout (>10s), no responde en puerto 1433

### 📈 **Ejemplo de respuesta:**
```
🟢 DATABASE STATUS REPORT
📈 Status: ALL SYSTEMS HEALTHY
🕐 Checked: 2024-11-20 16:30:00 UTC
🤖 Triggered by: @ApiDB mention
📈 Total Databases: 3 | ✅ Healthy: 3 | ⚠️ Warning: 0 | ❌ Critical: 0

🟢 HEALTHY DATABASES:
   • SQL Server 1 (0.12s) | Conn: 85
   • SQL Server 2 (0.18s) | Conn: 42  
   • SQL Server 3 (0.09s) | Conn: 156
```

---

## 🆘 COMANDOS ÚTILES

### Actualizar código Lambda
```bash
# Comprimir nuevo código
zip -r lambda-update.zip db_health_notifier.py

# Subir a Lambda (AWS CLI)
aws lambda update-function-code --function-name db-health-notifier --zip-file fileb://lambda-update.zip
```

### Ver logs en tiempo real
```bash
aws logs tail /aws/lambda/db-health-notifier --follow
```

### Test desde línea de comandos
```bash
aws lambda invoke --function-name db-health-notifier response.json
cat response.json
```

---

## 📞 SOPORTE

### Si no funciona:
1. **Verificar logs CloudWatch** primero
2. **Test manual** en Lambda
3. **Verificar Event Subscriptions** en Slack
4. **Verificar conectividad** SQL Server
5. **Verificar permisos** del usuario monitoring_user

### Métricas a vigilar:
- **Lambda Duration**: < 30 seg
- **Lambda Errors**: 0%  
- **TCP Connection Time**: < 5 seg
- **Database Response Time**: < 3 seg

¡Tu bot @ApiDB está listo! 🎉

**Para usar:** Menciona `@ApiDB` en cualquier canal donde esté el bot, o envíale un DM con "status".