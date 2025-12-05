-- Script completo para crear usuario de monitoreo con TODOS los permisos necesarios
-- Usuario: APIBD_LOGIN (cambia este nombre según tus necesidades)
-- Contraseña: MonitoringUser123! (cambia esta contraseña por una segura)

USE master;
GO

-- Crear el login a nivel de servidor
IF NOT EXISTS (SELECT * FROM sys.server_principals WHERE name = 'APIBD_LOGIN')
BEGIN
    CREATE LOGIN APIBD_LOGIN WITH PASSWORD = 'MonitoringUser123!', CHECK_POLICY = OFF;
    PRINT 'Login APIBD_LOGIN creado exitosamente.';
END
ELSE
BEGIN
    PRINT 'Login APIBD_LOGIN ya existe.';
END
GO

-- PERMISOS CRÍTICOS A NIVEL SERVIDOR
-- Estos son necesarios para las consultas DMV que usa el sistema de monitoreo

-- 1. VIEW SERVER STATE - Para acceso a sys.dm_exec_sessions, sys.dm_exec_requests, etc.
GRANT VIEW SERVER STATE TO APIBD_LOGIN;
PRINT 'Permiso VIEW SERVER STATE otorgado.';

-- 2. VIEW ANY DATABASE - Para poder ver información de todas las bases de datos
GRANT VIEW ANY DATABASE TO APIBD_LOGIN;
PRINT 'Permiso VIEW ANY DATABASE otorgado.';

-- 3. CONNECT SQL - Permiso básico de conexión (usualmente ya incluido)
GRANT CONNECT SQL TO APIBD_LOGIN;
PRINT 'Permiso CONNECT SQL otorgado.';

-- 4. VIEW ANY DEFINITION - Para poder ver definiciones de objetos si es necesario
GRANT VIEW ANY DEFINITION TO APIBD_LOGIN;
PRINT 'Permiso VIEW ANY DEFINITION otorgado.';

GO

-- Crear usuario en la base de datos master
USE master;
GO

IF NOT EXISTS (SELECT * FROM sys.database_principals WHERE name = 'APIBD_LOGIN')
BEGIN
    CREATE USER APIBD_LOGIN FOR LOGIN APIBD_LOGIN;
    PRINT 'Usuario APIBD_LOGIN creado en la base de datos master.';
END
ELSE
BEGIN
    PRINT 'Usuario APIBD_LOGIN ya existe en master.';
END
GO

-- PERMISOS EN MASTER
-- Agregar al rol db_datareader en master
ALTER ROLE db_datareader ADD MEMBER APIBD_LOGIN;
PRINT 'Usuario agregado al rol db_datareader en master.';

-- VIEW DATABASE STATE para métricas de nivel de base de datos
GRANT VIEW DATABASE STATE TO APIBD_LOGIN;
PRINT 'Permiso VIEW DATABASE STATE otorgado en master.';

GO

-- Script dinámico para crear el usuario en todas las bases de datos
DECLARE @sql NVARCHAR(MAX) = '';
DECLARE @dbname NVARCHAR(128);

-- Cursor para recorrer todas las bases de datos
DECLARE db_cursor CURSOR FOR 
SELECT name 
FROM sys.databases 
WHERE state = 0  -- Solo bases de datos online
  AND name NOT IN ('master', 'tempdb', 'model', 'msdb')  -- Excluir bases del sistema excepto master
ORDER BY name;

OPEN db_cursor;
FETCH NEXT FROM db_cursor INTO @dbname;

WHILE @@FETCH_STATUS = 0
BEGIN
    SET @sql = 'USE [' + @dbname + ']; ' +
               'IF NOT EXISTS (SELECT * FROM sys.database_principals WHERE name = ''APIBD_LOGIN'') ' +
               'BEGIN ' +
               '    CREATE USER APIBD_LOGIN FOR LOGIN APIBD_LOGIN; ' +
               '    PRINT ''Usuario APIBD_LOGIN creado en base de datos: ' + @dbname + '''; ' +
               'END ' +
               'ELSE ' +
               'BEGIN ' +
               '    PRINT ''Usuario APIBD_LOGIN ya existe en: ' + @dbname + '''; ' +
               'END; ' +
               
               -- PERMISOS NECESARIOS EN CADA BASE DE DATOS
               'ALTER ROLE db_datareader ADD MEMBER APIBD_LOGIN; ' +
               'GRANT VIEW DATABASE STATE TO APIBD_LOGIN; ' +
               'PRINT ''Permisos otorgados en: ' + @dbname + ''';';
    
    EXEC sp_executesql @sql;
    
    FETCH NEXT FROM db_cursor INTO @dbname;
END

CLOSE db_cursor;
DEALLOCATE db_cursor;
GO

PRINT '=== RESUMEN DE PERMISOS OTORGADOS ===';
PRINT '1. VIEW SERVER STATE - Para sys.dm_exec_sessions, sys.dm_exec_requests, etc.';
PRINT '2. VIEW ANY DATABASE - Para ver información de todas las bases de datos';
PRINT '3. CONNECT SQL - Conexión básica al servidor';
PRINT '4. VIEW ANY DEFINITION - Ver definiciones de objetos';
PRINT '5. db_datareader - Lectura de datos en todas las bases';
PRINT '6. VIEW DATABASE STATE - Métricas específicas de cada base de datos';
PRINT '';
PRINT 'Script completado. Usuario APIBD_LOGIN creado con TODOS los permisos necesarios.';
PRINT 'IMPORTANTE: Cambia la contraseña por defecto por una segura antes de usar en producción.';
GO

-- VERIFICACIÓN DETALLADA DE PERMISOS
PRINT '';
PRINT '=== VERIFICACIÓN DE PERMISOS ===';

-- Verificar login a nivel servidor
SELECT 
    'SERVER LOGIN' AS Tipo,
    name AS Nombre,
    create_date AS FechaCreacion,
    is_disabled AS Deshabilitado
FROM sys.server_principals 
WHERE name = 'APIBD_LOGIN';

-- Verificar TODOS los permisos a nivel servidor
SELECT 
    'SERVER PERMISSION' AS Tipo,
    p.permission_name AS Permiso,
    p.state_desc AS Estado,
    pr.name AS Principal
FROM sys.server_permissions p
JOIN sys.server_principals pr ON p.grantee_principal_id = pr.principal_id
WHERE pr.name = 'APIBD_LOGIN'
ORDER BY p.permission_name;

-- Script para verificar permisos en cada base de datos
DECLARE @verification_sql NVARCHAR(MAX) = '';
DECLARE @db_name NVARCHAR(128);

DECLARE verify_cursor CURSOR FOR 
SELECT name 
FROM sys.databases 
WHERE state = 0;

OPEN verify_cursor;
FETCH NEXT FROM verify_cursor INTO @db_name;

WHILE @@FETCH_STATUS = 0
BEGIN
    SET @verification_sql = 'USE [' + @db_name + ']; ' +
                           'SELECT ''' + @db_name + ''' AS BaseDatos, ' +
                           '       ''USER'' AS TipoObjeto, ' +
                           '       dp.name AS Nombre, ' +
                           '       dp.type_desc AS Tipo ' +
                           'FROM sys.database_principals dp ' +
                           'WHERE dp.name = ''APIBD_LOGIN'' ' +
                           'UNION ALL ' +
                           'SELECT ''' + @db_name + ''' AS BaseDatos, ' +
                           '       ''ROLE MEMBERSHIP'' AS TipoObjeto, ' +
                           '       r.name AS Nombre, ' +
                           '       ''ROLE'' AS Tipo ' +
                           'FROM sys.database_principals dp ' +
                           'JOIN sys.database_role_members rm ON dp.principal_id = rm.member_principal_id ' +
                           'JOIN sys.database_principals r ON rm.role_principal_id = r.principal_id ' +
                           'WHERE dp.name = ''APIBD_LOGIN'' ' +
                           'UNION ALL ' +
                           'SELECT ''' + @db_name + ''' AS BaseDatos, ' +
                           '       ''DATABASE PERMISSION'' AS TipoObjeto, ' +
                           '       p.permission_name AS Nombre, ' +
                           '       p.state_desc AS Tipo ' +
                           'FROM sys.database_permissions p ' +
                           'JOIN sys.database_principals pr ON p.grantee_principal_id = pr.principal_id ' +
                           'WHERE pr.name = ''APIBD_LOGIN'';';
    
    EXEC sp_executesql @verification_sql;
    
    FETCH NEXT FROM verify_cursor INTO @db_name;
END

CLOSE verify_cursor;
DEALLOCATE verify_cursor;
GO