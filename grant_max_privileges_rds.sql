-- =====================================================
-- Script para otorgar máximos privilegios en RDS SQL Server
-- =====================================================
-- IMPORTANTE: En RDS SQL Server NO existe el usuario 'sa'
--             AWS usa un "Master User" con privilegios elevados
--
-- PROPÓSITO: Otorgar máximos privilegios disponibles en RDS a un usuario
-- =====================================================

USE master;
GO

PRINT '=========================================================';
PRINT 'OTORGAR MÁXIMOS PRIVILEGIOS EN RDS SQL SERVER';
PRINT 'Fecha: ' + CONVERT(VARCHAR(20), GETDATE(), 120);
PRINT '=========================================================';
PRINT '';

-- =====================================================
-- CONFIGURACIÓN: CAMBIAR ESTE USUARIO
-- =====================================================
-- Reemplaza con el usuario al que quieres dar máximos privilegios
DECLARE @usuario NVARCHAR(128) = 'TU_USUARIO_AQUI';  -- 👈 Cambiar por tu usuario

PRINT 'Usuario a elevar privilegios: ' + @usuario;
PRINT '';

-- =====================================================
-- INFORMACIÓN IMPORTANTE SOBRE RDS
-- =====================================================
PRINT '⚠️ IMPORTANTE - LIMITACIONES DE RDS SQL SERVER:';
PRINT '';
PRINT '1. NO existe usuario "sa" en RDS - AWS lo deshabilita por seguridad';
PRINT '2. El "Master User" creado al lanzar RDS tiene máximos privilegios';
PRINT '3. Roles de servidor NO disponibles en RDS:';
PRINT '   - sysadmin (bloqueado por AWS)';
PRINT '   - securityadmin (bloqueado por AWS)';
PRINT '   - serveradmin (bloqueado por AWS)';
PRINT '';
PRINT '4. Roles de servidor DISPONIBLES en RDS:';
PRINT '   ✓ processadmin - Gestionar procesos';
PRINT '   ✓ setupadmin - Gestionar linked servers';
PRINT '   ✓ dbcreator - Crear/modificar bases de datos';
PRINT '   ✓ diskadmin - Gestionar archivos de disco';
PRINT '   ✓ bulkadmin - Operaciones BULK INSERT';
PRINT '';
PRINT '=========================================================';
PRINT '';

-- =====================================================
-- VERIFICAR QUE EL USUARIO EXISTE
-- =====================================================
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = @usuario)
BEGIN
    PRINT '❌ ERROR: El usuario ' + @usuario + ' no existe.';
    PRINT '';
    PRINT '📋 Usuarios disponibles en esta instancia RDS:';
    SELECT 
        name AS Usuario, 
        type_desc AS Tipo,
        is_disabled AS Deshabilitado,
        create_date AS FechaCreacion
    FROM sys.server_principals
    WHERE type IN ('S', 'U')
      AND name NOT LIKE '##%'
      AND name NOT LIKE 'NT %'
      AND name NOT IN ('rdsadmin', 'rdsa')
    ORDER BY name;
    
    PRINT '';
    PRINT '💡 TIP: Si necesitas crear un nuevo usuario con máximos privilegios:';
    PRINT '   1. Conéctate como Master User de RDS';
    PRINT '   2. Ejecuta: CREATE LOGIN [nuevo_usuario] WITH PASSWORD = ''password'';';
    PRINT '   3. Luego ejecuta este script con el nuevo usuario';
    RETURN;
END

PRINT '✓ Usuario ' + @usuario + ' encontrado';
PRINT '';

-- =====================================================
-- OTORGAR ROLES DE SERVIDOR DISPONIBLES EN RDS
-- =====================================================
PRINT 'Otorgando roles de servidor disponibles en RDS...';
PRINT '';

-- Role: processadmin
BEGIN TRY
    IF IS_SRVROLEMEMBER('processadmin', @usuario) = 0
    BEGIN
        EXEC sp_addsrvrolemember @usuario, 'processadmin';
        PRINT '  ✓ Agregado a processadmin (gestionar procesos)';
    END
    ELSE
        PRINT '  ℹ Ya es miembro de processadmin';
END TRY
BEGIN CATCH
    PRINT '  ⚠ Error en processadmin: ' + ERROR_MESSAGE();
END CATCH

-- Role: setupadmin
BEGIN TRY
    IF IS_SRVROLEMEMBER('setupadmin', @usuario) = 0
    BEGIN
        EXEC sp_addsrvrolemember @usuario, 'setupadmin';
        PRINT '  ✓ Agregado a setupadmin (gestionar linked servers)';
    END
    ELSE
        PRINT '  ℹ Ya es miembro de setupadmin';
END TRY
BEGIN CATCH
    PRINT '  ⚠ Error en setupadmin: ' + ERROR_MESSAGE();
END CATCH

-- Role: dbcreator
BEGIN TRY
    IF IS_SRVROLEMEMBER('dbcreator', @usuario) = 0
    BEGIN
        EXEC sp_addsrvrolemember @usuario, 'dbcreator';
        PRINT '  ✓ Agregado a dbcreator (crear/modificar bases de datos)';
    END
    ELSE
        PRINT '  ℹ Ya es miembro de dbcreator';
END TRY
BEGIN CATCH
    PRINT '  ⚠ Error en dbcreator: ' + ERROR_MESSAGE();
END CATCH

-- Role: diskadmin
BEGIN TRY
    IF IS_SRVROLEMEMBER('diskadmin', @usuario) = 0
    BEGIN
        EXEC sp_addsrvrolemember @usuario, 'diskadmin';
        PRINT '  ✓ Agregado a diskadmin (gestionar archivos)';
    END
    ELSE
        PRINT '  ℹ Ya es miembro de diskadmin';
END TRY
BEGIN CATCH
    PRINT '  ⚠ Error en diskadmin: ' + ERROR_MESSAGE();
END CATCH

-- Role: bulkadmin
BEGIN TRY
    IF IS_SRVROLEMEMBER('bulkadmin', @usuario) = 0
    BEGIN
        EXEC sp_addsrvrolemember @usuario, 'bulkadmin';
        PRINT '  ✓ Agregado a bulkadmin (operaciones BULK INSERT)';
    END
    ELSE
        PRINT '  ℹ Ya es miembro de bulkadmin';
END TRY
BEGIN CATCH
    PRINT '  ⚠ Error en bulkadmin: ' + ERROR_MESSAGE();
END CATCH

PRINT '';

-- =====================================================
-- OTORGAR PERMISOS DE SERVIDOR ADICIONALES
-- =====================================================
PRINT 'Otorgando permisos adicionales de servidor...';
PRINT '';

BEGIN TRY
    GRANT VIEW SERVER STATE TO [sa_usuario];
    PRINT '  ✓ VIEW SERVER STATE otorgado';
END TRY
BEGIN CATCH
    PRINT '  ⚠ VIEW SERVER STATE: ' + ERROR_MESSAGE();
END CATCH

BEGIN TRY
    GRANT VIEW ANY DATABASE TO [sa_usuario];
    PRINT '  ✓ VIEW ANY DATABASE otorgado';
END TRY
BEGIN CATCH
    PRINT '  ⚠ VIEW ANY DATABASE: ' + ERROR_MESSAGE();
END CATCH

BEGIN TRY
    GRANT VIEW ANY DEFINITION TO [sa_usuario];
    PRINT '  ✓ VIEW ANY DEFINITION otorgado';
END TRY
BEGIN CATCH
    PRINT '  ⚠ VIEW ANY DEFINITION: ' + ERROR_MESSAGE();
END CATCH

BEGIN TRY
    GRANT ALTER ANY LOGIN TO [sa_usuario];
    PRINT '  ✓ ALTER ANY LOGIN otorgado (crear/modificar logins)';
END TRY
BEGIN CATCH
    PRINT '  ⚠ ALTER ANY LOGIN: ' + ERROR_MESSAGE();
END CATCH

BEGIN TRY
    GRANT ALTER ANY DATABASE TO [sa_usuario];
    PRINT '  ✓ ALTER ANY DATABASE otorgado';
END TRY
BEGIN CATCH
    PRINT '  ⚠ ALTER ANY DATABASE: ' + ERROR_MESSAGE();
END CATCH

PRINT '';

-- =====================================================
-- OTORGAR DB_OWNER EN TODAS LAS BASES DE DATOS
-- =====================================================
PRINT 'Otorgando db_owner en todas las bases de datos...';
PRINT '';

DECLARE @sql NVARCHAR(MAX);
DECLARE @dbname NVARCHAR(128);

DECLARE db_cursor CURSOR FOR
SELECT name
FROM sys.databases
WHERE state_desc = 'ONLINE'
  AND name NOT IN ('rdsadmin')
ORDER BY name;

OPEN db_cursor;
FETCH NEXT FROM db_cursor INTO @dbname;

WHILE @@FETCH_STATUS = 0
BEGIN
    BEGIN TRY
        -- Crear usuario si no existe
        SET @sql = N'USE [' + @dbname + N']; 
                     IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = ''' + @usuario + N''')
                     CREATE USER [' + @usuario + N'] FOR LOGIN [' + @usuario + N'];';
        EXEC sp_executesql @sql;
        
        -- Agregar a db_owner
        SET @sql = N'USE [' + @dbname + N']; 
                     ALTER ROLE db_owner ADD MEMBER [' + @usuario + N'];';
        EXEC sp_executesql @sql;
        
        PRINT '  ✓ db_owner otorgado en: ' + @dbname;
    END TRY
    BEGIN CATCH
        PRINT '  ⚠ Error en ' + @dbname + ': ' + ERROR_MESSAGE();
    END CATCH
    
    FETCH NEXT FROM db_cursor INTO @dbname;
END

CLOSE db_cursor;
DEALLOCATE db_cursor;

PRINT '';

-- =====================================================
-- VERIFICACIÓN FINAL
-- =====================================================
PRINT '=========================================================';
PRINT 'VERIFICACIÓN DE PRIVILEGIOS';
PRINT '=========================================================';
PRINT '';

PRINT 'Roles de servidor del usuario:';
SELECT 
    r.name AS Rol,
    CASE 
        WHEN IS_SRVROLEMEMBER(r.name, @usuario) = 1 THEN '✓ Miembro'
        ELSE '✗ No miembro'
    END AS Estado
FROM sys.server_principals r
WHERE r.type = 'R'
  AND r.name NOT LIKE '##%'
ORDER BY r.name;

PRINT '';
PRINT 'Permisos de servidor:';
SELECT 
    permission_name AS Permiso,
    state_desc AS Estado
FROM sys.server_permissions p
JOIN sys.server_principals pr ON p.grantee_principal_id = pr.principal_id
WHERE pr.name = @usuario
ORDER BY permission_name;

PRINT '';

-- =====================================================
-- INFORMACIÓN FINAL
-- =====================================================
PRINT '=========================================================';
PRINT '✅ PRIVILEGIOS MÁXIMOS OTORGADOS EN RDS';
PRINT '=========================================================';
PRINT '';
PRINT '📋 RESUMEN:';
PRINT '';
PRINT 'Usuario ' + @usuario + ' ahora tiene:';
PRINT '  ✓ Máximos roles de servidor disponibles en RDS';
PRINT '  ✓ Permisos de servidor críticos (VIEW, ALTER)';
PRINT '  ✓ db_owner en todas las bases de datos';
PRINT '';
PRINT '⚠️ LIMITACIONES DE RDS (NO disponibles):';
PRINT '  ✗ Rol sysadmin (bloqueado por AWS)';
PRINT '  ✗ Acceso físico a archivos del servidor';
PRINT '  ✗ Modificación de configuración de instancia (vía AWS Console)';
PRINT '  ✗ Acceso a base de datos rdsadmin (reservada para AWS)';
PRINT '';
PRINT '💡 Para cambios de configuración de instancia:';
PRINT '   → Usar AWS RDS Console o AWS CLI';
PRINT '   → Modificar Parameter Groups en AWS';
PRINT '';
PRINT '=========================================================';

GO
